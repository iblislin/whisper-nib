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
- Outcomes, never a silent one: PRIMARY (go on starting), WOKE (exit 0), WAITING (exit 0: another
  second launch already waits for the same primary), NOT_RESPONDING and STILL_STARTING (tell the
  user; the other process is never killed).
- The holder says "I am still starting" in a way the kernel ties to the holder's life (a phase
  line in the lock file under the flock; a second named mutex on Windows), so a second launch can
  tell a slow start from a hang (#137): it waits up to STARTING_TIMEOUT_S for the former and
  keeps today's WAKE_TIMEOUT_S for the latter. Design note section 6.4.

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
# The holder is alive but was still starting when the (longer) starting limit ran out (#137).
STILL_STARTING = 'still_starting'
# The holder is still starting and another second launch waits for it and will bring its window to
# the front (an earlier one; on Windows a newer one): this launch has nothing left to do (#137, no
# pile-up).
WAITING = 'waiting'

# How long a launch that lost the lock keeps trying while the holder does NOT say it is starting.
# Chromium's ProcessSingleton waits 20 s for its ACK. The same figure counts again from the moment
# a holder that was starting says it is ready, so "ready and then hung" is reported as fast as it
# always was.
WAKE_TIMEOUT_S = 20.0
RETRY_INTERVAL_S = 0.2
# How long a launch waits while the holder says it is starting (#137). Measured on a Windows
# machine whose disk was busy right after a restart: the first copy needed 72 s from its claim
# until its settings window was ready (event loop running a little earlier). 120 s is 1.7 times
# that, and the figure the issue itself suggested; a start that takes longer is reported as
# "still starting", never as a hang. The wait is cheap (a poll every STARTING_RETRY_INTERVAL_S).
STARTING_TIMEOUT_S = 120.0
STARTING_RETRY_INTERVAL_S = 0.5
CONNECT_WAIT_MS = 200
ACK_WAIT_MS = 200
# Windows, after the primary's answer: how long the right to take the foreground is kept alive
# while the primary builds its window (2 to 3 s measured, more on a busy disk), and how often.
SHOWN_LIMIT_S = 15.0
SHOWN_POLL_MS = 100

# The request on the correction socket (main.on_ipc_ready) and the primary's answer.
SHOW_REQUEST = 'show'
SHOW_ACK = b'ok\n'

# The exit status of a launch that found a primary it could not wake (NOT_RESPONDING or
# CANNOT_WAKE); the systemd unit does not restart on it.
EXIT_NOT_RESPONDING = 3

ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183

LOCK_SUFFIX = '.lock'
# The lock of the one second launch that waits for a starting primary (#137), beside the primary's.
WAITER_SUFFIX = '.wait'
# Windows, appended to the primary mutex's name: the extra mutex of a primary that is starting,
# and the shared memory that names the newest launch that waits (NewestWaiter).
STARTING_MUTEX_SUFFIX = '-starting'
WAITER_SUFFIX_WINDOWS = '-newest-waiter'
SYNCHRONIZE = 0x00100000

# The phase lines in the POSIX lock file (the line after the pid).
PHASE_STARTING = 'starting'
PHASE_READY = 'ready'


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


def _pid_alive(pid):
    """POSIX only (os.kill(pid, 0) on Windows would end the process)."""
    if pid <= 0 or os.name != 'posix':
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True         # PermissionError: it exists
    return True


class PosixLock:
    """flock on a per-user file. The file is never deleted (unlink + recreate lets two
    processes each lock a different inode of one path)."""

    def __init__(self, path, phases=True):
        self.path = path
        self.fd = None
        self.phases = phases        # the waiter's lock (#137) has no phase to tell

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
        self._write_phase(PHASE_STARTING)
        return True

    def _write_phase(self, phase):
        """`<pid>\n<phase>\n`, replacing whatever an earlier holder left. Written in place and
        cut to length afterwards, so a reader never sees an empty file in between. Best effort:
        a failure only means a second launch cannot tell the phase (it then waits as before).
        The first line is for a person; the second is read by is_starting()."""
        if self.fd is None:
            return
        try:
            data = f'{os.getpid()}\n{phase}\n'.encode('ascii') if self.phases \
                else f'{os.getpid()}\n'.encode('ascii')
            os.pwrite(self.fd, data, 0)
            os.ftruncate(self.fd, len(data))
        except OSError:
            pass

    def mark_ready(self):
        """The holder's event loop is running: it now answers a wake request."""
        if self.phases:
            self._write_phase(PHASE_READY)

    def is_starting(self):
        """Whether the process that holds this lock says it is still starting. Call it on a lock
        this process does NOT hold (it lost try_acquire).

        The line is only trusted while its pid is alive: a holder that died while starting leaves
        "starting" behind, but then the lock is free and nobody reads it; the one case where
        the file outlives its writer under a held lock is a later holder that could not write
        (a full disk), and a dead pid then gives False. A reused pid in that same case is the
        residual risk (design note 6.4). A holder of an older version overwrites the file with
        its pid alone, which has no phase line: False, the behaviour before #137."""
        try:
            with open(self.path, 'rb') as f:
                text = f.read(64).decode('ascii', 'replace')
        except OSError:
            return False
        words = text.split()
        if len(words) < 2 or words[1] != PHASE_STARTING:
            return False
        try:
            pid = int(words[0])
        except ValueError:
            return False
        return _pid_alive(pid)

    def holder_executable(self):
        """The program of the process that holds this lock, or None when that cannot be told. Call
        it on a lock this process does NOT hold.

        The pid in the file only counts when the kernel agrees (/proc/locks: this pid has a lock
        on this file), so neither what an earlier holder left nor a reused pid can name the wrong
        program. Every version writes its pid there, and from its first moment on: this knows a
        holder that is still starting, long before there is a socket (#33)."""
        try:
            with open(self.path, 'rb') as f:
                pid = f.read(64).split()[0].decode('ascii')
                inode = str(os.fstat(f.fileno()).st_ino)
            with open('/proc/locks', encoding='ascii', errors='replace') as f:
                # "1: FLOCK  ADVISORY  WRITE 4711 08:02:131 0 EOF"; the device is left out, it is
                # not the one stat() gives on btrfs
                held = any(words[4:5] == [pid] and words[5].rpartition(':')[2] == inode
                           for words in map(str.split, f) if len(words) > 5)
            return os.readlink(f'/proc/{int(pid)}/exe') if held else None
        except (OSError, ValueError, IndexError):
            return None

    def release(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            os.close(fd)        # closing the only fd of the open file drops the flock


class WindowsMutex:
    """A named mutex used for its existence only: never owned, never waited on."""

    def __init__(self, name, kernel32=None, phases=True):
        self.name = name
        self.handle = None
        self._k = kernel32
        self.phases = phases        # False: a mutex with no phase to tell
        self.starting_handle = None

    def _kernel32(self):
        if self._k is None:
            import ctypes
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateMutexW.restype = ctypes.c_void_p
            k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            k.CloseHandle.restype = ctypes.c_int
            k.CloseHandle.argtypes = [ctypes.c_void_p]
            k.OpenMutexW.restype = ctypes.c_void_p
            k.OpenMutexW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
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
        self._mark_starting()
        return True

    def _mark_starting(self):
        """Hold a second named mutex, `<name>-starting`, until mark_ready(). A kernel object has
        no pid to reuse, no clock and no folder: it exists exactly as long as the holder keeps
        its handle, and the kernel closes that when the holder dies. Best effort: when the name
        is already taken (a squatter) or the call fails, there is no marker and a second launch
        behaves as before #137."""
        if not self.phases:
            return
        try:
            k = self._kernel32()
            handle = k.CreateMutexW(None, False, self.name + STARTING_MUTEX_SUFFIX)
            error = k.get_last_error()
            if not handle:
                return
            if error == ERROR_ALREADY_EXISTS:
                k.CloseHandle(handle)
                return
            self.starting_handle = handle
        except Exception:  # noqa: BLE001 -- the marker is an extra, never a reason not to start
            pass

    def mark_ready(self):
        """The holder's event loop is running: it now answers a wake request."""
        handle, self.starting_handle = self.starting_handle, None
        if handle is not None:
            self._kernel32().CloseHandle(handle)

    def is_starting(self):
        """Whether the holder still has its `-starting` mutex open. Call it on a lock this
        process does NOT hold. OpenMutexW only looks: unlike CreateMutexW it never makes the
        object, so a probe cannot disturb the holder, and nothing is left to close but the probe's
        own handle. Not found, access denied (a squatter's object: not ours to trust) and any
        failure all mean False, the behaviour before #137."""
        try:
            k = self._kernel32()
            handle = k.OpenMutexW(SYNCHRONIZE, False, self.name + STARTING_MUTEX_SUFFIX)
            if not handle:
                return False
            k.CloseHandle(handle)
            return True
        except Exception:  # noqa: BLE001
            return False

    def release(self):
        self.mark_ready()
        handle, self.handle = self.handle, None
        if handle is not None:
            self._kernel32().CloseHandle(handle)


class NewestWaiter:
    """Windows: of the launches that wait for a starting primary, only the newest goes on.

    Windows gives the right to take the foreground to the process the user started last and
    takes it from the others at the next click (design note §6.4), so a launch that gave up for
    an earlier one, as on Linux, would leave the waiting to a process that may no longer bring
    the window up. Each launch writes its process id into a few bytes of named shared memory,
    and one that reads another id leaves. The kernel drops the memory with the last launch that
    has it open: no file, nothing stale."""

    SIZE = 8

    def __init__(self, name, pid=None, open_page=None):
        self.name = name
        self.mark = (os.getpid() if pid is None else pid).to_bytes(self.SIZE, 'little')
        self._open_page = open_page or self._shared_memory
        self.page = None

    def _shared_memory(self, name):
        import mmap
        return mmap.mmap(-1, self.SIZE, tagname=name)

    def try_acquire(self):
        self.page = self._open_page(self.name)
        self.page[:self.SIZE] = self.mark
        return True

    def replaced(self):
        return self.page is not None and bytes(self.page[:self.SIZE]) != self.mark

    def release(self):
        page, self.page = self.page, None
        if page is not None:
            page.close()


def make_lock(platform=None, environ=None, kernel32=None):
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        return WindowsMutex(mutex_name(instance_name(environ, platform)), kernel32=kernel32)
    return PosixLock(lock_path(environ))


def make_waiter_lock(platform=None, environ=None):
    """What keeps it to one second launch that waits for a starting primary (#137), named after
    the primary's lock: a lock the first one takes, with no phase of its own; on Windows the
    newest one wins instead (NewestWaiter)."""
    platform = sys.platform if platform is None else platform
    if platform == 'win32':
        return NewestWaiter(mutex_name(instance_name(environ, platform)) + WAITER_SUFFIX_WINDOWS)
    return PosixLock(lock_path(environ) + WAITER_SUFFIX, phases=False)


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


ASFW_ANY = -1


def allow_foreground(pid=ASFW_ANY):
    """Windows: hand this launch's right to take the foreground on to the primary (ASFW_ANY),
    or its window only flashes in the taskbar; the same call as bin/whisper-correct. `pid`: to one
    process only (main.report_not_responding). Windows refuses it to a process that has no
    right."""
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(pid)


class Waker:
    """Ask the primary to come to the front; one connection, kept while it is open."""

    def __init__(self, name=None, ensure_app=_ensure_qt_app, allow_foreground=allow_foreground,
                 clock=time.monotonic):
        self.name = name or instance_name()
        self.ensure_app = ensure_app
        self.allow_foreground = allow_foreground
        # Called on every connection before the right is passed on: claim() closes its
        # notification here, because the shell takes the right away when it handles one.
        self.before_show = lambda: None
        self.clock = clock
        self.sock = None
        self.buffer = b''

    def step(self):
        """One short attempt; True once the primary has answered.

        The right to take the foreground is passed on at the moment it is used, directly before
        `show` is written and again while the primary has not brought its window up yet (design
        note §6.4): it lasts only until the next click or key press, or until any process passes
        a right on. This process has kept its own since claim_at_entry()."""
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
            self.before_show()
            self.allow_foreground()
            sock.write(SHOW_REQUEST.encode('ascii') + b'\n')
            sock.waitForBytesWritten(CONNECT_WAIT_MS)
        else:
            self.allow_foreground()     # asked already, the window has not come up yet
        sock = self.sock
        sock.waitForReadyRead(ACK_WAIT_MS)
        self.buffer += bytes(sock.readAll())
        if SHOW_ACK in self.buffer:
            self.keep_right_until_shown()
            return True
        if sock.state() == QLocalSocket.UnconnectedState:
            # The server went away (an old primary shutting down): start over, closing this
            # one rather than merely forgetting it.
            self.close()
        return False

    def keep_right_until_shown(self):
        """Windows: the primary answers first and then brings its window up, which takes seconds
        when the window is not built yet; it closes the connection after that (main.on_ipc_ready).
        Until then the right is passed on again and again, so that a tray notification of the
        primary cannot take it away in between. At once over when the window exists."""
        if sys.platform != 'win32':
            return
        limit = self.clock() + SHOWN_LIMIT_S
        while self.sock.state() == self.sock.LocalSocketState.ConnectedState and self.clock() < limit:
            self.allow_foreground()
            self.sock.waitForDisconnected(SHOWN_POLL_MS)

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


def is_other_install(lock, waker=None):
    """For the AppImage: whether the running primary is some other kind of WhisperNib. Its own kind
    has the same program name, on another mount. The lock says who holds it; where it cannot, the
    socket is asked, unless `waker` has a connection already. False when neither can tell."""
    if not (getattr(sys, 'frozen', False) and sys.platform == 'linux'):
        return False
    try:
        other = lock.holder_executable()
        if other is None and getattr(waker, 'sock', None) is None:
            other = primary_executable(instance_name())
    except Exception:  # noqa: BLE001 -- an extra question, never a reason to stop
        return False
    return other is not None and os.path.basename(other) != os.path.basename(sys.executable)


_held = None    # the lock this process holds as the primary


def held():
    return _held


def mark_ready():
    """The primary's event loop is running (main.WhisperWriterApp.run, from the loop's first
    turn): a second launch may stop treating this process as starting. Harmless when no lock is
    held (a guest, the guard off) and never raises."""
    lock = _held
    if lock is not None:
        try:
            lock.mark_ready()
        except Exception as e:  # noqa: BLE001
            print(f'Single instance: cannot mark this run ready ({e!r}).')


def release():
    """Let go of the primary lock (cleanup before exit or restart); harmless when not held."""
    global _held
    lock, _held = _held, None
    if lock is not None:
        lock.release()


def _holder_starting(lock, log):
    """Whether the holder of `lock` says it is still starting; a lock without the question (a
    test double) or one that cannot answer says no, which is the behaviour before #137."""
    ask = getattr(lock, 'is_starting', None)
    if ask is None:
        return False
    try:
        return bool(ask())
    except Exception as e:  # noqa: BLE001
        log(f'Single instance: cannot read the holder\'s phase ({e!r}); treating it as ready.')
        return False


def _new_notice(factory, now):
    """The notification of the one waiting launch (#138): `factory(now)` or the real one
    (early_notice.make_notice, imported only here, so a launch that never waits does not load
    it). None when there is none; never raises, whatever goes wrong is silent."""
    try:
        if factory is None:
            from whisperwriter import early_notice
            factory = early_notice.make_notice
        return factory(now)
    except Exception:  # noqa: BLE001 -- best effort
        return None


def _close_notice(notice):
    if notice is not None:
        try:
            notice.close()
        except Exception:  # noqa: BLE001
            pass


def claim(timeout_s=WAKE_TIMEOUT_S, lock=None, waker=None, clock=time.monotonic,
          sleep=time.sleep, log=print, ensure_app=_ensure_qt_app,
          starting_timeout_s=STARTING_TIMEOUT_S, waiter_lock=None, notice_factory=None):
    """Become the primary, or wake the one that is.

    Returns PRIMARY, WOKE, WAITING, STILL_STARTING, NOT_RESPONDING, CANNOT_WAKE or OTHER_INSTALL.
    Fails open (PRIMARY, one log line) on any unexpected exception, in the lock or in the waking
    (design note §5.3).

    While the holder says it is starting (#137) the limit is `starting_timeout_s` and the retry
    slower, and only one second launch waits (`waiter_lock`): a further one returns WAITING at
    once, or, on Windows, takes the waiting over and the earlier one returns WAITING. When the
    holder says it is ready, the limit is `timeout_s` counted from that moment."""
    global _held
    started = clock()
    deadline = started + timeout_s
    starting_deadline = started + starting_timeout_s
    starting = False                # the holder's phase at the last look
    waiter = None                   # this launch's waiter lock, once it has taken it
    notice = None                   # the "still starting" notification, only the waiter has one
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
            # Asked every time, and before anything waits: another holder may have come, and the
            # AppImage has nothing to wait for while a source install starts (#33).
            if waker is None and is_other_install(lock, waker_made):
                log('Single instance: the WhisperNib of a source install is running.')
                return OTHER_INSTALL
            if waker_made is None:
                # Before the phase is read: a launch with no socket to wake with must not take
                # the waiter lock, and reports at once whatever the holder is doing.
                try:
                    name = instance_name()
                    if name is None:
                        log('Single instance: another WhisperNib holds the lock, but it cannot '
                            'be woken: this user has no local socket.')
                        return CANNOT_WAKE
                    waker_made = Waker(name, ensure_app=ensure_app)
                except Exception as e:  # noqa: BLE001 -- the same fail-open rule as the lock
                    log(f'Single instance: cannot reach the running WhisperNib ({e!r}); the '
                        'guard is off for this run.')
                    return PRIMARY
            replaced = getattr(waiter, 'replaced', None)        # Windows only: NewestWaiter
            if replaced is not None and replaced():
                log('Single instance: a newer launch waits for WhisperNib instead.')
                return WAITING
            now = clock()
            seen = _holder_starting(lock, log)
            if seen and not starting:
                # First sight of a starting holder: only one second launch waits for it.
                # (Kept for the rest of the claim: a second try would find our own lock busy.)
                if waiter is None:
                    try:
                        candidate = waiter_lock or make_waiter_lock()
                        taken = candidate.try_acquire()
                    except Exception as e:  # noqa: BLE001 -- the waiting is an extra; wait anyway
                        log(f'Single instance: cannot take the waiter lock ({e!r}); '
                            'waiting anyway.')
                        candidate, taken = None, True
                    if not taken:
                        log('Single instance: WhisperNib is still starting and another launch '
                            'is already waiting for it; that one brings it to the front.')
                        return WAITING
                    waiter = candidate
                    # The one waiting launch is also the one that may show the notice (#138).
                    if waiter is not None:
                        notice = _new_notice(notice_factory, now)
                        if sys.platform == 'win32':
                            # Connected: closed for good, before the right to the foreground is
                            # passed on (Waker.step), and not shown after it.
                            waker_made.before_show = lambda: _close_notice(notice)
                log(f'Single instance: WhisperNib is still starting; waiting up to '
                    f'{starting_timeout_s:g} s for it.')
            elif starting and not seen:
                # It said "ready": the usual limit counts from here, so a holder that was ready
                # and does not answer is reported as fast as it always was.
                deadline = now + timeout_s
                log('Single instance: WhisperNib finished starting.')
                _close_notice(notice)           # the wake that follows is the sign of life
            starting = seen
            if now >= (starting_deadline if starting else deadline):
                if starting:
                    log(f'Single instance: WhisperNib is still starting after '
                        f'{starting_timeout_s:g} s.')
                    return STILL_STARTING
                log(f'Single instance: another WhisperNib holds the lock but is not responding '
                    f'(no answer within {timeout_s:g} s).')
                return NOT_RESPONDING
            if starting and notice is not None:
                notice.tick(now)
            try:
                woke = waker_made.step()
            except Exception as e:  # noqa: BLE001 -- the same fail-open rule as the lock
                log(f'Single instance: cannot reach the running WhisperNib ({e!r}); the guard '
                    'is off for this run.')
                return PRIMARY
            if woke:
                log('Single instance: WhisperNib is already running; it was brought to the front.')
                return WOKE
            sleep(STARTING_RETRY_INTERVAL_S if starting else RETRY_INTERVAL_S)
    finally:
        _close_notice(notice)           # before anything else can raise, whichever way we end
        if waiter is not None:
            waiter.release()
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
    correction_ipc and, only while it waits for a primary, QtCore and QtNetwork.

    On Windows the launch first passes its right to take the foreground on to itself: the one it
    was started with wears off 30 to 45 s after the start (measured), and a cold start from a busy
    disk has used most of that when it gets here; the one passed on lasts (design note §6.4)."""
    if not guarded(argv):
        return None
    try:
        allow_foreground(os.getpid())
    except Exception as e:  # noqa: BLE001 -- an extra, never a reason not to start
        print(f'Single instance: cannot keep the right to the foreground ({e!r}).')
    return (claim_fn or claim)()
