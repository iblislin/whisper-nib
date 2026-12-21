# Single instance: design note (0.2.1, issue #5)

The spec is `docs/rc8-plan.md` § Later (0.2.1), first item. This note checks the prior art
and the platform behaviour that spec relies on, records where the evidence led away from it,
and then states the design. It was written before the code, in its own commit.

## 1. The problem in one paragraph

A second launch, for example a double-clicked shortcut, starts a second full WhisperWriter.
That means two tray icons, the model loaded twice on the GPU, and every dictation typed twice.
"Connect to the running copy, and listen myself if nobody answers" is check-then-act. Two
launches a moment apart can both fail to connect, because the first is still starting, and
then both become primary. So the decision of who is primary has to be one atomic operation,
and the wake-up message to the primary comes after it, as a separate step.

## 2. Prior art (verified)

| Project | Who is primary | How a later launch reaches it | Crash of the primary | Hung primary |
|---|---|---|---|---|
| Qt Solutions `QtSingleApplication` (`QtLocalPeer`) | a **non-blocking file lock** (`QtLockedFile::lock(WriteLock, false)`) on `<socketName>-lockfile` in the temp dir | `QLocalSocket` to a `QLocalServer`; the name carries the uid (Unix) or session id (Windows); the client tries twice, *"in case the other instance is just starting up"*, and waits for an `"ack"` reply | the lock is an OS file lock, so the kernel drops it; a leftover Unix socket file is removed and listen is retried | `sendMessage` returns false after its timeout |
| itay-grudev `SingleApplication` (MIT plus a no-ML-training clause) | a `QSharedMemory` block; the first process to find it absent is primary | `QLocalSocket` to the primary's `QLocalServer`; the primary emits `instanceStarted()` | README: *"can recover from being forcefully killed on \*nix systems"*: it resets the block when no instance runs | no timeout is documented |
| Chromium `ProcessSingleton` (POSIX) | a `SingletonLock` **symlink** whose target is `hostname-pid` | `SingletonSocket` (a Unix socket in a temp dir, plus a cookie checked before and after connecting); sends the cwd and argv; the primary replies `ACK` (or `SHUTDOWN`) | same-host lock whose PID is not Chrome: unlinked; another host: the user is asked | `kTimeoutInSeconds = 20`; then *"the first process will be considered as hung"* and is **sent SIGKILL** |
| Firefox `nsProfileLock` (Unix) | **`fcntl(F_SETLK)` on `.parentlock` first**, *"more reliable on a local machine, but may not be supported by an NFS server"*; a symlink `IP:+pid` as the fallback | n/a (remote control is a separate mechanism) | fcntl locks are dropped by the kernel; symlinks are removed by a fatal-signal handler | n/a |

Sources:
- QtSingleApplication: https://github.com/qtproject/qt-solutions/blob/master/qtsingleapplication/src/qtlocalpeer.cpp
- SingleApplication: https://github.com/itay-grudev/SingleApplication (README)
- Chromium: https://chromium.googlesource.com/chromium/src/+/main/chrome/browser/process_singleton_posix.cc (header comment)
- Firefox: https://searchfox.org/mozilla-central/source/toolkit/profile/nsProfileLock.cpp

What we take from them:
- **Lock first, then IPC** is exactly QtSingleApplication's structure. It uses a non-blocking OS
  file lock, then a local server, then a client that retries because the primary may still be
  starting, and waits for an ack.
- **A kernel-held lock beats a PID heuristic.** Firefox prefers fcntl for that reason, and
  Chromium and SingleApplication each need their own stale-lock recovery code.
- **An ack with a bounded wait.** Chromium uses 20 s, and we use the same figure (§6).
- **We do not copy Chromium's SIGKILL of a hung primary.** The spec forbids it: the old process
  may be typing or saving.

## 3. Platform semantics relied on (verified, with what could not be)

### 3.1 `QLockFile` (considered, not chosen)

Qt docs (https://doc.qt.io/qt-6/qlockfile.html) and qtbase `dev` source
(https://github.com/qt/qtbase/blob/dev/src/corelib/io/qlockfile.cpp,
`qlockfile_unix.cpp`):
- The lock file stores the **PID**, the **app name** (`processNameByPid(pid)`), the
  **hostname**, and in recent Qt also the **machine id** and **boot id**.
- `tryLock` creates the file with `O_CREAT|O_EXCL`, then also takes `flock(LOCK_EX|LOCK_NB)` on it.
- On failure it checks `isApparentlyStale()`. That returns true **if the file is older than
  `staleLockTime` (default 30 s), checked before the PID**, if the boot id differs, or if
  `isProcessRunning(pid, appname)` is false.
- `isProcessRunning` is `kill(pid, 0)`. On Linux it then compares the basename of
  `/proc/<pid>/exe` with the stored app name, which is the PID-reuse check.
- The stale file is removed only if `removeStaleLock()` can take the `flock`. A live holder
  therefore keeps its lock on a local filesystem even when the file "looks stale".

What this means for us:
- **PID reuse is caught only by the executable's basename.** From source, every WhisperWriter
  process is `python3.12`, so any other Python process that reuses a crashed primary's PID
  looks like "WhisperWriter still running".
- The 30 s age rule rescues that case only because Qt then falls through to the `flock` test.
  With `setStaleLockTime(0)`, which you would set so a long-running holder does not look stale,
  the PID-reuse case would block startup until that unrelated process exits.
- In the end, the correctness of QLockFile on Linux rests on the `flock` it takes underneath.

**Decision (deviation from the spec's "or QLockFile"):** on Linux we take that `flock`
directly (Python's `fcntl.flock`). The kernel releases it when the holding process dies, for
any reason including SIGKILL, and nothing compares PIDs, hostnames or app names. No PID-reuse
case exists to review. The lock file is never deleted (see §5.1).

### 3.2 `CreateMutexW` (Windows)

https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-createmutexw:
- *"If the mutex is a named mutex and the object existed before this function call, the
  return value is a handle to the existing object, and GetLastError returns
  ERROR_ALREADY_EXISTS."* Creation and the "already exists" answer come from one call, so the
  test is atomic.
- *"If lpMutexAttributes is NULL, the handle cannot be inherited by child processes."*
- *"The system closes the handle automatically when the process terminates. The mutex object
  is destroyed when its last handle has been closed."* So a crashed or killed primary releases it.
- The `Local\` prefix puts the name in the **session** namespace (Kernel Object Namespaces).
- The same page warns: *"a malicious user can create this mutex before you do and prevent your
  application from starting … To limit your application to one instance per user, create a
  locked file in the user's profile directory."*

Consequences for our design:
- **The losing side must close the handle it was given.** Otherwise the loser's own handle
  keeps the mutex object alive after the old primary exits. Every later `CreateMutexW` in its
  retry loop would then report `ERROR_ALREADY_EXISTS` until the timeout, and the update or
  restart hand-over would deadlock against itself. Tested with a fake kernel32.
- `Local\` is per session, not per user. Two accounts in one session (`runas`) would share it,
  so the name also carries the user name (§5.2).
- **About squatting:** a process that pre-creates the name can only make our launch take the
  "not responding" path. That path shows a message and starts nothing. It does not end up in
  a silent state or a hang. Such a process would already be running in this user's session,
  where it could do worse. The spec's preference for the mutex (immediate release by the
  kernel) stands.

Not verified here: the exact delay between `TerminateProcess` and the handle being closed.
The docs give no figure. The Windows B smoke test in the plan (double-click ten times, then end
the task and relaunch) is where this gets measured.

### 3.3 `QLocalServer` / `QLocalSocket`

Qt docs (https://doc.qt.io/qt-6/qlocalserver.html):
- `listen()`: *"On Windows, two local servers can listen to the same pipe at the same time,
  but each incoming connection will go to any one of them."* This confirms the spec: on
  Windows a successful listen does not show there is no other instance. qtbase
  `qlocalserver_win.cpp` passes `PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED` and
  `PIPE_UNLIMITED_INSTANCES`. `FILE_FLAG_FIRST_PIPE_INSTANCE` is **not** used.
- `removeServer()`: *"On Windows, this function does nothing; on Unix, it removes the socket
  file … Be careful to avoid removing sockets of running instances."* Today every launch calls
  it, and that is the rc.8 [QUIRK]: a second copy unlinks the first one's socket. After this
  change, only the lock holder ever reaches `start_ipc_server()`, so a socket file it finds
  is stale by construction.
- On Linux a client's `connect()` to a Unix socket succeeds while the server process is not
  accepting. The kernel queues the connection in the listen backlog. So "connected" proves
  nothing about liveness, and an explicit **ack line** from the primary's event loop is what
  proves it is responsive. Measured with PySide6 6.12.1: a request and an ack round-trip
  through `waitForConnected` / `waitForReadyRead` with no event loop running in the client.
- **Names versus paths** (round 2, review m1). The docs say of `listen(name)`: *"Usually you
  would just pass in a name like "foo", but on Unix this could also be a path such as
  "/tmp/foo" and on Windows this could be a pipe path such as "\\.\pipe\foo"."* A bare name
  on Unix is placed under `QDir::tempPath()`. Measured with PySide6 6.12.1:
  - `QDir.tempPath()` re-reads `$TMPDIR` on every call, so two launches with different
    `TMPDIR` look for different socket files. A healthy primary would then look hung.
  - An absolute path listens and connects, and `UserAccessOption` gives the socket file mode
    0700. Closing the server removes the file.
  - Path length: 106 bytes listen; 107, 108 and 120 bytes fail with
    `QLocalServer::listen: Name error` (`sun_path` is 108 bytes).

  So on Linux the socket is an absolute per-user path (§5.1). On Windows the pipe namespace
  `\\.\pipe\` is the same for every environment, and the bare name stays.

## 4. Where the evidence differs from the spec

1. **Linux lock = `fcntl.flock`, not `QLockFile`** (§3.1). It is the same kernel primitive
   QLockFile relies on underneath, without the PID/app-name heuristics. As a result, no
   PID-reuse case remains.
2. **The loser also retries the lock, not only the connection.** The spec has the loser retry
   only the connect. With that alone, a restart (`restart_app` starts the new process while the
   old one is still exiting) would find the lock held and the socket closed, and would wrongly
   report "not responding". Retrying both covers the hand-over (§7). It stays deadlock-free,
   because the lock is only ever *tried* (§8).
3. **`--replay` runs as a guest, not "unaffected".** It is a full GUI run with its own model
   and tray (docs/debug-trace.md). Letting it skip the guard but keep `start_ipc_server()`
   would unlink the real primary's socket, which is the old quirk again. A guest therefore
   takes neither the lock nor the socket (§6.3).
4. **Startup before the event loop runs.** The primary listens only near the end of
   `initialize_components()`, after `create_local_model()`, which can load a model for
   seconds. It answers only once `app.exec()` runs. So a second launch during the first one's
   startup waits, and the timeout has to cover a normal startup (§6.1).
5. **The whisper-server child is tied to the app on a crash on every platform** (the Linux gap
   was closed by #37; see the last bullet). The spec asks to verify that a dead primary never
   leaves the GPU held.
   - **Windows:** verified by reading `win_job.py` and `whispercpp_backend.py`. The child is
     assigned to a `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` job whose only handle the app holds,
     and the kernel kills the job when the app dies.
   - **Linux: was a known gap (review m4b), closed by #37.** The backend used to register only
     `atexit(self.close)`, so a SIGKILL of a primary started from a shortcut left
     whisper-server running and holding the GPU (under the systemd unit the cgroup stopped
     it), and the next primary started its own server alongside the orphan. Now the child
     is started with `prctl(PR_SET_PDEATHSIG, SIGTERM)` (`src/whisperwriter/pdeathsig.py`), so the kernel
     terminates it when the app dies, by any means. Three prctl(2) caveats decided the shape
     of the fix, and each is covered by a test with real processes (`tests/test_pdeathsig.py`):
     - *The signal follows the forking thread, not the process.* whisper-server is started from
       the short-lived `engine-reload` worker (and, on a crash restart, from a per-take
       thread). A plain `preexec_fn` there killed the server the moment that thread returned,
       with the app still running (measured: exit -15 about 0.5 s later). Every spawn
       therefore runs on one long-lived daemon thread, which ends only with the process.
     - *The parent may die before prctl runs.* The child compares `getppid()` with the app's
       pid (read before the fork) after setting the signal, and exits if they differ.
     - *`preexec_fn` in a multithreaded program can deadlock.* The function does no import
       and one foreign call; libc's `prctl` is resolved before the fork. `posix_spawn` has no
       pdeathsig attribute, and a launcher in front of the server (`setpriv --pdeathsig`, a
       Python stub) would cost a new dependency or an interpreter start, and would still
       need the long-lived forking thread and still leave the race open.

     Windows keeps the Job Object and macOS has no equivalent (`spawn` is a plain call there).
     A pidfile sweep for orphans left by an older version is not done. The guard covers every
     server started by this version on.
6. **Where the lock lives was derived from the environment in round 1** (review B1). It is now
   a function of the uid alone (§5.1). With round 1's `$XDG_RUNTIME_DIR`-first rule, a launch
   without that variable (sudo -u, env -i, a session without pam_systemd) locked a different
   file. It became a second primary and then unlinked the first one's socket. That is the
   rc.8 quirk again, so "stale by construction" (§3.3) was false.
7. **The claim comes before `prepare_frozen_environment()`** (review m3). `prepare` seeds
   `config.yaml` with an `exists()`-then-`copyfile` sequence and opens the log. A losing
   launch must not write user files, so it now exits before `prepare` runs (§6.1).

## 5. The lock

### 5.1 Linux (and any non-Windows OS)

- **One location rule for the lock AND the socket, from the uid and the host alone**
  (round 2 B1/m1; host added in round 3 for I2): `correction_ipc.posix_paths(uid, passwd
  home, host identity)` gives
  - `<home>/.config/WhisperWriter/whisperwriter-<uid>-<tag>.lock`, and
  - `<home>/.config/WhisperWriter/whisperwriter-<uid>-<tag>.sock` beside it.
- `<home>` is `pwd.getpwuid(os.getuid()).pw_dir`.
- `<tag>` is 12 hex digits of a salted SHA-256 of the host identity (round 4, n2), chosen in
  this order:
  1. `/etc/machine-id`;
  2. `/var/lib/dbus/machine-id`;
  3. `socket.gethostname()`.

  The tag has a fixed length, so the 106-byte socket rule depends on the home path only.
  machine-id(5) asks that the ID be treated as confidential, so it never appears raw in a file
  name. An empty file or systemd's `uninitialized` placeholder is skipped.
- `$HOME`, `$XDG_RUNTIME_DIR`, `$TMPDIR` and `$APPDATA` are never read in the normal case.
  So every launch of one uid on one host finds the same lock and the same socket, whatever
  its environment.
- **Why the host** (round 3, review I2): an NFS-shared home is shared by every host that
  mounts it, and Linux emulates `flock` on NFS with server-side locks. Host B would therefore
  see host A's lock, but a Unix socket only reaches processes on its own host. Without the host
  in the name, B would report 「已在執行但沒有回應」 for as long as A runs. With it, each host
  has its own primary, which is what a user logged in on two machines wants.
- **Why a machine-id rather than the host name** (round 4): it survives a rename of the
  machine and a DHCP-assigned name. With the host name, a rename while a primary runs let the
  next launch become a second primary. That gap now remains only on a system with no
  machine-id at all, where the host name is the fallback.
- When the socket path is longer than Qt's 106 bytes (§3.3), the socket moves to
  `/run/user/<uid>/whisperwriter-<uid>-<tag>.sock` (if that directory is ours and mode 0700).
  Otherwise there is **no socket** (round 4, n4). Round 3 fell back to a bare name, which Qt
  would put in the shared, TMPDIR-dependent temp dir. The lock never leaves the home, so
  there is still at most one primary; the cost is that a second launch cannot wake it, and it
  reports "not responding".
- Why not `/run/user/<uid>` always: it exists only while the user has a logind session. A
  primary started without one, followed by a login, would put two launches on two files.
- **No passwd entry** (round 3, review B2): a container run with `--user $(id -u)`, or a
  failed LDAP/SSSD lookup, makes `pwd.getpwuid` raise `KeyError`. Then, and only then,
  `_passwd_home` uses the process's own home (`expanduser('~')`) if that is absolute, and
  prints one line saying so. Why this fallback: with no passwd entry nothing derived from the
  uid alone names a home, and in a container `$HOME` is fixed by the image, the same for every
  launch. The normal case still reads no environment. Accepted residual risk (round 4, n3): a
  *transient* `getpwuid` failure, such as an LDAP/SSSD hiccup, in one launch while `$HOME`
  differs from `pw_dir` makes that launch use another lock, and it can become a second
  primary.
- **With no absolute `$HOME` either, there is no lock and no socket.** `ipc_name()` returns
  `None`, `lock_path()` raises `OSError`, `claim()` fails open ("guard is off"),
  `start_ipc_server` runs without the socket, and `bin/whisper-correct` exits 1 with a line.
  None of them raises.
  - Round 3's first version fell back to `<temp dir>/whisperwriter-home-<uid>`. An automated
    security review rejected that: a predictable name in the shared `/tmp` can be pre-created
    or symlinked by another local user, to hold our lock (denial of start) or to redirect our
    writes.
  - Failing open was preferred over an `lstat`-every-component / `O_NOFOLLOW` check: it is
    simpler, and this case is already degenerate.
  - A test spies on `os.open`, `os.makedirs`, `os.mkdir` and `open` through that whole path,
    `claim()` included, and asserts nothing under the temp dir is created or opened. A
    built-in control checks that the spy sees a temp-dir open. Round 3's version of this test
    pre-created a symlink under a patched `tempfile.gettempdir`; once the code stopped
    calling that function, the test could no longer fail, so it was replaced (round 4).
- Never in `/tmp`, where another user could pre-create or symlink the name.
- **Test seams**, never set in production:
  - `WHISPERWRITER_IPC_NAME` overrides the socket; an absolute value puts the lock at
    `<value>.lock`.
  - `WHISPERWRITER_TEST_PASSWD_HOME` and `WHISPERWRITER_TEST_HOST_ID` replace only the
    passwd home and the host identity inside `default_posix_paths()`, so a process test still
    runs the production derivation (round 3, review I3) and never touches the real files.
  - All three are listed on the 「診斷」 page (`diagnostics.ENV_ALLOW`, round 4, n5), so one
    left set by accident is visible. A test pins that list.
- `start_ipc_server` creates the directory (mode 0700) before listening. If that fails (a
  read-only home), it prints a line and the program carries on without the socket, exactly as
  after a failed listen (round 3, review B2).
- **A primary that cannot listen lets go of the lock** (round 5, code review). This covers
  both a socket directory it cannot make and a failed `listen()`.
  - Without this, every later launch would wait 20 s and report a healthy app as "not
    responding".
  - With it, the guard degrades to off for that run: a second launch becomes a second
    primary. That is the same trade as fail-open (§5.3), and it is printed.
  - A home on a filesystem without Unix sockets (some FUSE and sshfs mounts; review m7) now
    falls under this rule instead of producing the false "not responding".
- **No socket path at all** (`ipc_name()` is None: the path is too long and `/run/user/<uid>`
  is not usable) is different, and **keeps** the lock. Every launch of this user on this host
  derives the same None, so a second launch can tell the situation apart without waiting.
  `claim()` returns `CANNOT_WAKE` at once, and the launch shows 「WhisperWriter 已在執行（無法喚醒
  視窗）」 ("open it from its tray icon"), then exits 3. It never becomes a second instance and
  never raises.
  - Before round 5, the waiting launch built a `Waker` on `None`. The review expected a
    traceback. Measured with PySide6 6.12.1: `connectToServer(None)` is accepted as an empty
    name and never connects, so the real symptom was a false "not responding" after 20 s.
  - Both tests for this fail if the check is removed.
- **Memoized per process** (round 5): `default_posix_paths()` and the Windows user are derived
  once per process, so a fallback warning prints once and the lock and the socket can never
  come from two different derivations within one run. The test seams bypass the memo, and
  `reset_cache()` clears it for tests.
- `os.open(path, O_RDWR | O_CREAT, 0o600)`, then `fcntl.flock(fd, LOCK_EX | LOCK_NB)`.
  `BlockingIOError` means *held by another process*. The fd is closed and the caller is told
  "busy".
- On success the file is truncated and our PID is written to it. The PID is for a person
  reading it. Nothing reads it back to make a decision.
- The fd is not inheritable. Python fds are non-inheritable by default (PEP 446), and a test
  asserts `os.get_inheritable(fd) is False`. So neither whisper-server nor a restarted process
  can keep the lock alive after the primary dies. That matters because a `flock` belongs to the
  open file description, which an inherited fd would share.
- **The file is never unlinked.** Deleting a flock'd file is the classic race: A holds inode 1,
  someone unlinks the path, C creates inode 2 and locks it, and now A and C are both primary.
  Leaving an empty-ish file behind is the safe trade.

### 5.2 Windows

- `CreateMutexW(NULL, FALSE, "Local\\<name>")`, with `<name>` from `ipc_name()`, i.e.
  `whisperwriter-<user>`. Any `\` in it becomes `_`, because the docs forbid a backslash after
  the prefix and in a pipe name.
- `<user>` comes from the process token, not the `USERNAME` variable (round 2), and since
  round 3 (review m6) it includes the domain: `GetUserNameExW(NameSamCompatible)` gives
  `DOMAIN\user`. A local `bob` and `CORP\bob` in one session, which `GetUserNameW` would both
  report as `bob`, therefore no longer share a name. Before that change, one of them got a
  false "not responding". If that call fails, `GetUserNameW`, then `USERNAME`. The change is
  tested with fake secur32/advapi32 objects; it has not been run on Windows.
- Scope: `Local\` is the session namespace, one per logon session (§3.2), and the name carries
  the token's user. A second session (fast user switching, RDP) or another account in this
  session therefore never meets this mutex. Nothing here reads the environment, so the Windows
  identity needed no change for B1. Only the user name moved from the variable to the token.
- A handle with `GetLastError() == ERROR_ALREADY_EXISTS` means busy, and the handle is
  **closed at once** (§3.2).
- `NULL` with `ERROR_ACCESS_DENIED` means the name exists and belongs to someone else: busy.
- On success, the handle is kept in a module global and never closed until `release()` or
  process exit. `bInitialOwner` is FALSE: the mutex is used for its existence, never waited on,
  so no thread ownership or abandonment semantics are involved.

### 5.3 A lock that cannot be taken for an unexpected reason

Examples: the data directory is not writable, `CreateMutexW` fails with some other error, or
building the lock path raises. In that case the app **starts anyway** (fail-open) and prints
one line saying the single-instance guard is off. Since round 3 (review B2) this covers **any**
exception in `claim()`, including building the lock (`make_lock`) and not only `OSError` from
taking it. Round 2 had `make_lock()` outside the guard, where `pwd`'s `KeyError` stopped startup.
Since round 5 (code review) it also covers the waking: building the `Waker` (which may create
the Qt application object) and every `step()`. The lock is then held by another process, so
failing open there can mean a second instance, and the log line says so. A guard that
prevents WhisperWriter from starting at all is worse than the bug it fixes.

## 6. The flow

### 6.1 A GUI launch

`single_instance.claim()` is the first thing a GUI launch does in `src/whisperwriter/main.py`: since #57 it
runs at the top of the module, through `single_instance.claim_at_entry(sys.argv[1:])`, before
the module's heavy imports (PySide6's widgets, the transcription engine, the UI, `semantic_qt`).
On Windows those imports were the whole of a 3.9 s wake. A `WOKE` launch exits right there,
having loaded the standard library, `correction_ipc`, `single_instance`, QtCore and QtNetwork
only. `PRIMARY`, `NOT_RESPONDING` and `CANNOT_WAKE` go on importing the rest, and the
`__main__` block at the bottom acts on the outcome (`_CLAIM`); the not-responding dialog is
therefore shown after the imports, as before. The claim runs **before `prepare_frozen_environment()`** (round 2, review m3), and so before any
config seeding, log file, model, tray or window. A launch that loses therefore writes no user
file: it never runs `seed_user_config`'s `exists()`-then-`copyfile`, which could truncate the
primary's fresh `config.yaml` during a burst of double-clicks right after an MSI install. The
alternative, atomic seeding (an O_EXCL temp file plus a no-clobber rename), was rejected for
two reasons:
- a loser could still win the rename and create the config, and the primary would then not
  see a first run, so it would not open its window;
- the loser would still open and append to the log.

The losing launch needs nothing from `prepare`: the theme finds its assets through
`app_paths.bundle_dir()`, not the cwd. In a windowed frozen build its `print()` goes nowhere
(Python's `print` returns when `sys.stdout` is `None`). The claim loops until a deadline
(`WAKE_TIMEOUT_S = 20`, Chromium's figure):

1. **Try the lock.** If it is taken, return `PRIMARY` and build the app normally.
2. Otherwise, if there is no open connection, **try to connect** to the primary's socket
   (`ipc_name()`, a short wait). On success, send `show\n` once.
3. With a connection open, **wait briefly for the line `ok`**. If it arrives, return `WOKE`:
   exit 0 without loading anything. If the server closes the connection (an old primary
   shutting down), drop it and continue the loop.
4. Sleep 200 ms and repeat.

At the deadline the outcome is `NOT_RESPONDING`. The launch shows a themed `Modal` (`ui/widgets/modal.py`):

- header 「WhisperWriter 已在執行但沒有回應」 (English source: *WhisperWriter is already
  running but not responding*);
- body 「它可能還在啟動（正在載入模型），請稍候再試一次。如果一直如此，請在工作管理員（Linux 上用 kill）
  結束 WhisperWriter，再重新開啟。」.

It then exits with status 3. It **never kills the other process**. Both texts go through the
app's catalogue (context `main`, `translations/whisperwriter_zh_TW.ts`).

The primary's side is one more request on the existing correction socket. `show` **first
writes `ok\n`**, then calls `show_window()` (the window's `bring_to_front()`), and an exception
from that is printed, not raised (round 2, review m4a). The answer means "this event loop is
alive", so a window that fails to come up must not make the next launch report a live primary
as hung. The existing `disconnectFromServer()` follows, and Qt flushes pending writes before
closing. `open` and `toggle` are
unchanged, and so is `bin/whisper-correct`.

A Qt application object is needed for the socket and for the dialog. `claim()` makes one
only when it first needs a socket, and since #57 it is a `QCoreApplication` (QtCore only; a
`QApplication` would load QtWidgets on the wake path). A `QCoreApplication` cannot become the
`QApplication` the program needs later, and Qt allows one application object per process, so
`claim()` shuts down the one it made (`QCoreApplication.shutdown()`) before it returns, whatever
the outcome; one made by anyone else is left alone. A launch that gets the lock on the first
try creates nothing. `WhisperWriterApp.__init__` still reuses an existing application object
instead of creating a second one.

Measured with PySide6 6.12.1 on Linux: `QLocalSocket` connects and round-trips `show`/`ok`
with no application object at all, but the object is kept, because the Windows named-pipe
socket has not been measured without one.

On Windows, `main.py` imports `ctranslate2` before Qt so that the system's MSVC runtime is
loaded first. The claim now runs before that import, so `claim()` loads it itself
(`_load_msvc_runtime_before_qt`) before its first Qt import, but only on the path that waits;
the MSI excludes `ctranslate2`, so there the import fails at once.

`systemd/whisperwriter.service` has `Restart=on-failure`. If the unit starts while another
copy hangs, exit status 3 would restart it every 5 s, with a new dialog each time. So the unit
gets `RestartPreventExitStatus=3`. A `WOKE` launch exits 0, which `on-failure` never restarts.

Why 20 s: during the primary's own startup, the second launch cannot get an answer until the
primary's event loop runs. A single bounded wait cannot tell "slow startup" from "hung". So the
message says both ("may still be starting … try again") rather than claiming a hang it cannot
prove.

**Since #137 the wait is no longer one bounded wait.** A primary now says whether it is still
starting (§6.4), and a launch that sees that waits up to `STARTING_TIMEOUT_S` (120 s) instead of 20 s.
The 20 s figure stays for a holder that does not say so: one that was ready and hangs, and one of
an older version. A start that runs out the longer limit ends in `STILL_STARTING`, which shows
its own text, not the not-responding one.

### 6.2 Headless modes: no guard at all

- `--selftest` and `--update-check` return before the guard, exactly as today (CI runs them
  next to nothing or next to a running app).

### 6.3 `--replay`: a guest

Any argument list containing `--replay` (and so `--replay-exit`, which needs it) runs as a
**guest**. It takes no lock and skips `start_ipc_server()` with one printed line, so a replay
next to the real app neither blocks nor is blocked, and does not steal its socket.
`--debug-trace` alone is an ordinary run and is guarded.

### 6.4 A primary that is still starting (#137)

**The failure.** Windows test machine, right after a restart, disk busy: the first copy claimed
the lock, logged `app start` at +55.9 s, `Qt ready` at +65.3 s and the settings window at
+72.3 s. The IPC server that answers a wake request exists only late in that time (it listens
near the end of `initialize_components()` and answers once `app.exec()` runs). A second launch
at, say, +30 s waited 20 s and showed 「已在執行但沒有回應」, although nothing was hung.

**What the second launch needs to know.** Whether the lock holder is *starting* (no answer
yet, one is coming) or has been *ready* (its event loop runs, so an answer is due in
milliseconds; no answer means a hang). Everything the lock stored before was the pid, for a
person, and on Windows nothing (a mutex has no payload).

**Options looked at.**

| Source of the fact | Verdict |
|---|---|
| The holder's pid and its **process creation time** (Windows `GetProcessTimes`, Linux `/proc/<pid>/stat`), compared with a start time written beside the lock | Rejected as the primary mechanism: it needs a file on Windows (there is none), a pid-reuse check on both, a clock that may be changed, and an extra ctypes call that nobody has run on Windows. It also answers "how old is the process", which is not the question: a process that is old and hung must not be called starting, and a young one can be ready. |
| An **age rule** ("the lock file is younger than two minutes, so it is starting") | Rejected: the file's time is a clock fact, a hung holder younger than the limit would be waited for, and an old holder that restarts its own start (a restart hand-over) is judged by a stale mtime. |
| **A phase the holder keeps in a kernel-tied place** | **Chosen.** The kernel ties it to the holder's life, so there is no pid to reuse, no clock, no stale value to expire. |

**The mechanism.**

- *Linux.* The lock file already holds the pid under the `flock`. It now holds
  `<pid>\nstarting\n` from the moment the holder takes the lock, rewritten to `<pid>\nready\n`
  by `single_instance.mark_ready()`. A second launch reads the file (no lock needed to read)
  and believes `starting` only while the pid in it is alive (`os.kill(pid, 0)`).
  - Written in place with `pwrite`, then cut to length: a reader never sees an empty file.
  - **A holder of an older version** overwrites the file with its pid alone (that is what it
    always did), so there is no phase line: not starting, the behaviour before #137. This is
    why the phase lives in the file the holder rewrites on every acquisition, and not in a
    file of its own that an old holder would leave behind.
  - **A dead holder:** the lock is free, and the next holder rewrites the file. A reader only
    looks while the lock is *held*. The one way the file outlives its writer under a held lock
    is a later holder that could not write (a full disk, a read-only file): a dead pid then
    reads as not starting. **Residual risk:** that same failure plus the dead pid reused by
    another process reads as starting, and the second launch waits the longer limit and
    then says "still starting" about a holder that is ready. It never kills anything, it
    costs a longer wait and a wrong word, and it needs two unrelated failures.
  - **A lock folder that cannot be written:** the lock cannot be made either, so the guard is
    off (§5.3) and there is no holder to ask. A phase that fails to *write* on a lock that was
    taken (`ENOSPC`) is swallowed: the holder has the lock, says nothing, and a second launch
    behaves as before.
- *Windows.* A second named mutex, `Local\<name>-starting`, created right after the main
  one and closed by `mark_ready()` (or by the kernel when the holder dies). A second launch
  probes with `OpenMutexW(SYNCHRONIZE)`, which only looks and never creates. Not found, access
  denied (an object that is not ours) and any failure mean not starting. If the name is
  already taken when the holder wants it (a squatter), the holder has no marker. A squatter can
  only make a second launch wait longer, which §3.2's squatting argument already accepts.
- **When "ready" is set.** `WhisperWriterApp.run()` schedules `mark_ready` with a zero timer
  before `app.exec()`: it runs on the loop's first turn, so it cannot run while the loop is not
  turning, and the ack of a wake request (which also needs the loop) cannot come before it.
  The tray, the model and the first-run window are all built before it; a wake request that
  arrives meanwhile sits in the socket backlog and is answered once the loop runs.
  (A nested loop in `__init__` that answers earlier is still fine: an ack is an ack, whatever
  the marker says.) On Windows `release()` also closes the marker, so a primary that gives up
  its lock (§5.1, "cannot listen") leaves none behind; on Linux a released lock's file is
  not read (nobody reads it while the lock is free) and the next holder rewrites it.

**The claim loop.** It looks at the phase each time the lock is still held:

- *starting:* the limit is `STARTING_TIMEOUT_S`, the retry interval `STARTING_RETRY_INTERVAL_S`
  (0.5 s, because nothing can answer yet), and the launch waits quietly. At the limit the outcome
  is `STILL_STARTING`.
- *not starting:* the limit is `WAKE_TIMEOUT_S`, the retry 0.2 s, the outcome
  `NOT_RESPONDING`, exactly as before.
- *starting, then ready:* the 20 s counts **from the moment the phase changed**. A holder that
  was ready and does not answer is therefore reported 20 s after it said ready, as fast as it
  ever was. (20 s from the launch's own start would be shorter, but then a launch that waited
  50 s for the start would report a hang the instant the holder became ready.)
- *the holder dies while starting:* the lock is free at the next try, the launch is the primary.
  The wait costs nothing it could not recover.

**Why 120 s.** The measured start was 72 s from claim to window, on a disk that was busy right after a
restart; the event loop ran a little before the window. 120 s is 1.7 times that and the figure
the issue suggested. It is a limit on a *quiet wait that costs a few KB of process*, not a
promise that a start takes that long. It is not 5 or 10 minutes because a first copy that
has not come up in two minutes deserves a word to the user, and `STILL_STARTING`'s text says
what to do next, including that the copy can be ended in the task manager if it is stuck.

**One waiter, not a queue.** Several second launches during a long start would each wait, each
hold a process and each, in the end, wake the window. A launch that sees `starting` takes a
second lock, the waiter lock (`<lock>.wait` on Linux, no phase of its own; on Windows the newest
launch takes the waiting over instead, next paragraph). One that finds it taken returns `WAITING` and exits 0 at once, before any
heavy import, with nothing shown: the launch that waits will bring the window to the front, which
is what the later launch wanted too. No dialog and no window pile up, whatever the number of
launches. The waiter lock is held only while waiting, it is tried and never waited on (§8: no
circular wait), and the kernel frees it if the waiter dies, after which the next launch is the
waiter. Failing to take it (a lock directory that cannot be written) does not stop the wait.
A launch that cannot wake at all (`CANNOT_WAKE`, no socket) is decided before the phase is read, so
it never takes the waiter lock.

**Windows: the window must come to the FRONT (2026-12-16, after 0.3.3-rc.1).** On a real machine
the window of rc.1 opened behind the window in use 18 times out of 19 after a wait (0.3.2: 3 of 5).
The rules are Microsoft's ("SetForegroundWindow" and "AllowSetForegroundWindow", Remarks): a
process may take the foreground when, among others, it is the foreground process, was started by it
or received the last input event, and it may pass that right on with `AllowSetForegroundWindow`.
The process it was passed to **loses it at the next input by the user that is not for it, and the
next time any process passes a right on to another one**. The primary was started a minute ago, so
it depends on what the second launch passes on. Four consequences, each measured:

- **The right is passed on when it is used**, not at the start of the wait: in `Waker.step()` after
  the connection stands and directly before `show` is written, for every new connection, and again
  at each later look while the answer is missing. Passed on once at the start, it was gone in 2 of 4
  runs without our notification and in 4 of 4 with it: the shell passes a right on itself when it
  handles a notification, the primary's own tray hints included.
- **Our notification is closed first** (`before_show`) and, being closed, not shown again. On Linux
  it stays until the holder says it is ready, as before.
- **It is kept alive until the window is up** (`keep_right_until_shown`). The primary answers
  `ok` first and then builds its window (2 to 3 s when it does not exist yet), while the shell is
  still working off the primary's tray hints. The primary closes the connection after that; until
  then, for at most `SHOWN_LIMIT_S`, the launch passes the right on every 100 ms. With the window
  already built this is over at once.
- **The newest launch waits, not the first** (`NewestWaiter`). Every further double click is input
  that takes the right from the launches before it: with three clicks, all calls of the first waiter
  were refused (18 of 18) and the window stayed behind (4 of 4). Only the launch of the last click has
  it. So each launch writes its process id into a few bytes of named shared memory
  (`Local\<name>-newest-waiter`), and a waiting launch that reads another id leaves with `WAITING`,
  at its next look. There is still one waiter, one notification and one dialog; the notification of
  the earlier launch goes and the newer one shows its own after the same delay.

**The dialogs** of a second launch had the same fault for another reason. Windows activates the
first window of a program by itself only for a while after its start: a plain dialog came to the
front 6 s and 22 s after the start and stayed behind after 125 s, with and without a notification.
Asking for it then (`SetForegroundWindow`, which is what `activateWindow()` is in Qt's Windows
plugin) was refused as well, 11 of 11. So `report_not_responding` passes the right on to its own
process before its first window and asks once the dialog is shown (`raise_()`,
`activateWindow()`). That works only together with the next point.

**The launch keeps its own right from its first moment.** The right a process has because the
foreground process started it wears off: `AllowSetForegroundWindow` still succeeded 20 and 30 s after
the start and was refused after 45, 60, 90 and 125 s, and with it every way to bring anything to the
front, the primary's window included. The right it passes on to ITSELF while it still has it
(`AllowSetForegroundWindow(own process id)`, the first thing `claim_at_entry()` does) is of the other
kind, the one that lasts until the next input or the next passing on, and was still good after 125 s,
7 of 7, in six of them with our notification shown and closed in between.
How long the first kind lasts is not documented ("It is possible for a process to be denied the
right ... even if it meets these conditions"); all of this is measured on one Windows version.

**What stays behind on purpose:** when the user goes on to work in another window while the launch
waits, the right is gone by the rules above, and the window opens behind with its taskbar button
flashing. That is what Windows wants ("An application cannot force a window to the foreground while
the user is working with another window"), and no trick is used against it: no simulated key
press, no `AttachThreadInput`, no topmost window. **The same happens when another program brings
itself to the front in the seconds in which the primary builds its window**, which is what programs
that start with the session do right after a log-on. In one of four real restarts with three double
clicks within 10 s it was Firefox: the launch had passed the right on 0.5 s after its claim and was
refused 1.5 s later. The other three were in front.

**What the user sees.** No window and no dialog while the wait lasts, but (since #138) one
system notification, after a short delay. Why no window or dialog:

- A window needs QtWidgets, which is the several-second import that #57 removed from this path.
  On exactly the slow machine that has this problem, that import would be the longest part of
  the second launch, and the wake would come later because of it. A second launch must stay cheap.
- A dialog is the thing that piles up (one per launch) and that has to be dismissed before the
  window appears.
- The waiter prints one line (`still starting; waiting up to 120 s`). The claim runs before the log
  file is opened (§6.1), so in the windowed build that line goes nowhere; it is for a console run
  and for the tests.
- At the limit the one waiter shows one dialog 「WhisperNib 還在啟動中」, loaded the same way as the
  not-responding one (after the full imports, by the `__main__` block). Exit status 3, so that the
  systemd unit's `RestartPreventExitStatus=3` applies to it too. The notification is gone by then,
  so the dialog stands alone.

**The notification (#138, `src/whisperwriter/early_notice.py`).** The click must not look ignored,
and the first copy shows nothing until its tray appears (65 s into the measured start). So the one
waiting launch asks the operating system for a notification, "WhisperNib 正在啟動 / 電腦剛開機時可能
要一分多鐘，好了會自動打開視窗。", and nothing more:

- **Who and when.** Only the launch that waits (on Linux a third and a fourth never make one; on
  Windows a newer launch takes the waiting over, and the earlier one's notification goes with it),
  after `NOTICE_DELAY_S` = 1.5 s of waiting. The wait loop ticks every 0.5 s while the holder is
  starting, so it appears between 1.5 and 2.0 s; a Windows balloon needs another half to one second
  of its own, so the user sees it about 3 s after the click, which is about where a click starts to
  look ignored. A copy that is ready within 1.5 s is woken and nothing was ever shown (a short flash
  that disappears at once is worse than no sign). **Once:** a notice that was closed is never shown
  again in the same launch.
- **Taken away** when the holder says it is ready (the wake that follows is the sign of life), on
  Windows already when it accepts the connection, shortly before that (see above), and in
  `claim()`'s `finally`, whichever way the wait ends: WOKE, STILL_STARTING (the dialog then stands
  alone), PRIMARY, a fail-open exception. Where the system lets a program do it: Windows
  `NIM_DELETE`, Linux `CloseNotification` with the id the daemon returned.
- **No Qt and no new dependency** (the #57 rule, `.claude/rules/startup-fast-paths.md`). Importing the
  module costs about 0.5 ms (7 ms cold) and loads nothing but `os` and `sys`; `ctypes` (Windows) and
  `subprocess` (Linux) are imported when the notice is shown, which costs about 27 ms on Linux
  (measured, 2026-12-16: a child process start, the import of `subprocess` and `shutil`). A
  test starts a fresh interpreter, imports the module, shows a notice through a fake process and
  fails if `PySide6`, `yaml`, `ctypes`, `i18n`, `main` or `numpy` was loaded, or if `subprocess`
  was loaded without showing one. `re` is not used (its import alone cost 10 ms).
- **Best effort, silent.** Every method swallows every failure; a failed show is not retried; the
  claim loop continues exactly as without the notice. macOS and a Linux without a notification tool
  or a session bus make none.
- **Windows.** `Shell_NotifyIconW` through ctypes: a message-only window of this process (the
  system class `STATIC` as a child of `HWND_MESSAGE`: nothing to register, no taskbar button, and
  it is how a program owns a tray icon with no visible window; that a `STATIC` window of this kind
  is accepted by `Shell_NotifyIconW` is unproved here, §6.5 item 8), `NIM_ADD` of a tray icon (the program's own icon:
  `ExtractIconExW` on `WhisperNib.exe` when frozen, the logo `.ico` from a checkout) and then
  `NIM_MODIFY` with `NIF_INFO`. Flags: `NIIF_USER | NIIF_LARGE_ICON` (the logo is the balloon's
  picture), `NIIF_NOSOUND`, and `NIIF_RESPECT_QUIET_TIME`: under Focus Assist or Do Not Disturb
  the system shows nothing, which is fine, and the wait goes on. The window and the icons are
  destroyed in `close()` with each step in its own `try`, so a failure half way still cleans up
  what exists. No message loop runs in this process; the shell shows the balloon without one.
  **AppUserModelID:** the program sets none today (`SetCurrentProcessExplicitAppUserModelID` is not
  called anywhere), and this change does not add one: Windows 10 and 11 turn a balloon into a toast
  whose header it takes from the process's AppUserModelID, and without one from the executable
  (`FileDescription` = "WhisperNib" in the version resource, `exe_version.py`, plus the start menu
  shortcut's name). Setting one would need the shortcut to carry the same ID to show a name, and
  would change the taskbar grouping of the running program, which is a separate decision. The
  title says "WhisperNib" and the icon is the logo either way. What Windows then writes as the app
  name is on the checklist (§6.5, item 8).
- **Linux.** `gdbus call --session ... org.freedesktop.Notifications.Notify` when `gdbus` is
  installed (app name `WhisperNib`, the logo as the icon, 15 s expiry as a safety net): it prints the
  notification's id, which `close()` hands to `CloseNotification`. Else `notify-send -a WhisperNib
  -i <logo> -t 15000` (no id, so no close: it expires by itself). Both are started detached
  (`start_new_session`, no stdin, no inherited terminal) and never waited on; later ticks look at the
  child, and one that runs longer than 5 s (a hung daemon) is killed, so the wait loop pays
  nothing for a daemon that does not answer. No session bus (`DBUS_SESSION_BUS_ADDRESS` unset and no
  `/run/user/<uid>/bus`) means no notification at all.
- **The user's language, without Qt's translator.** The process has no `QTranslator`, and importing
  `i18n` would import PySide6. The language is chosen by the rule `i18n.choose_language` applies later:
  (1) the saved `misc.ui_language` when it is `zh_TW` or `en`, read by a read-only scan of the lines of
  `config.yaml` (a top-level `misc:` and an indented `ui_language:` under it; no YAML import, no
  `ConfigManager`, which may upgrade and rewrite the file the running copy owns); else (2) the
  system's first display language: Windows `GetUserPreferredUILanguages`, Linux the first of
  `LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, `LANG`; any Traditional Chinese tag gives zh-TW, anything else
  English (the same `language_tags.is_traditional_chinese`, now a Qt-free module that `i18n` re-exports).
  Only the two texts are needed, so the zh-TW copy sits in the module
  (`tests/test_i18n_coverage.py` lists the two literals as allowed) and `tests/test_early_notice.py`
  compares them with the compiled catalogue, so `translations/whisperwriter_zh_TW.ts` stays the one
  source. The language is looked up when the notice is shown, not before.

**Proved on a real Windows (zh-TW Windows Server 2022, 2026-12-16, 0.3.3-rc.1):** the `-starting`
mutex, the wait and its limits, the notification with its texts, logo and "WhisperNib" as the app
name, and that it goes again. Not proved: a slow start right after a restart (the first copy was
suspended instead), Focus Assist, and the notification in English. The unit tests use fakes for
every Windows call. The checklist for the test machine is §6.5.

### 6.5 Checklist for the Windows test machine (#137)

**"In front" is measured, never judged by whether the window came up** (in 0.3.3-rc.1 it came up
every time, behind the window in use): another window is open and covers the place (Explorer is enough);
the second launch is a real double click or Enter in Explorer, so that Windows gives it the right
a user's click gives; then, about 2 s after the window appeared and with no input in between,
`GetForegroundWindow()` is the window, and `WindowFromPoint` at a grid of points over its rectangle
(9 x 9) finds it at every one. A window that stayed behind has 0 of 81. Repeat each case at least
five times: the fault is a matter of order in time, and 0.3.2 had it in some runs only. Include
waits of 100 s: the right a process is started with wears off after 30 to 45 s, so a version that
passes every row with a wait of 8 s can fail every one with 100 s (one did). While a
*ready* copy is suspended its keyboard hook slows all input of the session down: resume or end it
soon.

1. Restart the machine, start WhisperNib, and within the first seconds start it again, two
   or three times in a row (the icon, then the Start menu entry). Expected: no dialog; the settings
   window comes to the front (as defined above) by itself once the first copy is up. When it stays
   behind, note what is in front: a program that started with the session and came up in the same
   seconds is the known limit (§6.4).
2. Process Explorer, Handles tab of the first copy while it starts: `Local\whisperwriter-<user>`
   and `Local\whisperwriter-<user>-starting` are both open; after the `settings window ready`
   line only the first one. A waiting second launch holds the section `...-newest-waiter`.
3. Hold the first copy in a start that never ends (suspend its process in Process Explorer
   before its tray shows) and start it again: after 120 s one dialog 「WhisperNib 還在啟動中」, in
   front, exit status 3; the first copy is untouched. Resume it, then start again: the window comes up at
   once.
4. Resume-then-hang: a copy that is up (tray visible) and suspended: the second launch reports
   「已在執行但沒有回應」 after about 20 s, as in 0.3.2, in front.
5. End the first copy in the task manager while a second launch waits: the second launch becomes
   the primary (its tray appears), with no dialog.
6. An update from 0.3.2 (an old holder has no `-starting` mutex): a second launch during the
   old copy's start behaves as in 0.3.2 (20 s).
7. The ctypes signature: `OpenMutexW(SYNCHRONIZE, FALSE, name)` returns a handle for a name that
   exists and NULL (`ERROR_FILE_NOT_FOUND`) for one that does not (a console run of the exe shows
   the claim's own lines, `still starting; waiting up to 120 s` and `finished starting`).

The notification (#138):

8. **See it for real.** Slow the first copy's start and watch the second. Suspend the first copy's
   process in Process Explorer (right-click, Suspend) right after it takes the lock (its
   `Local\whisperwriter-<user>-starting` mutex is open), then start WhisperNib again from the
   Start menu. About 3 s later a notification appears: title 「WhisperNib 正在啟動」 (English on an
   English system), the text 「電腦剛開機時可能要一分多鐘，好了會自動打開視窗。」, the WhisperNib
   logo, no sound. Note what Windows shows as the app name above it. Resume the first copy: when its
   window comes to the front the notification is gone (or, if Windows keeps toasts in the
   notification center, say so). A second WhisperNib tray icon flashes in the notification area
   for the length of the balloon, then disappears.
9. Start WhisperNib a third and a fourth time while it is up: the earlier waiting launch leaves
   within about 2 s and takes its notification along, the newest one shows its own; never two at
   once, no window, one waiting process. Resume the first copy: one window, in front.
10. A first copy that is ready within 1 s of the second launch: no notification at all.
11. Turn Focus Assist (Do Not Disturb) on and repeat 8: nothing is shown (fine), the window still
    comes up by itself, and there is no leftover tray icon.
12. Set the display language to English and then to Traditional Chinese in Windows and repeat 8;
    also `ui_language: zh_TW` / `en` in `config.yaml` against a differing system language (the
    saved setting wins).
13. End the second launch in the task manager while the notification is up: the stray tray icon goes
    away when the mouse is moved over the notification area (the shell removes icons of dead
    processes lazily; this is the one leftover the program cannot prevent).
14. Task Manager, Details: the waiting second launch's memory stays small (no Qt widgets), and
    `WhisperNib.exe` loads no `Qt6Widgets.dll` while it waits.

### 6.6 The Linux AppImage next to a source install (#33, 2026-12-16)

- **The lock and the socket are shared.** The AppImage keeps its settings, recordings and keys
  apart from a source install, but two programs on one hotkey record and paste everything twice,
  so there is one primary per user whatever its kind. Both derive the same paths (§5.1), and
  nothing but the lock, the waiter's lock and the socket file is written there.
- **The AppImage neither wakes a source install nor waits for one.** Its window would pass for the
  AppImage's own, and the user would change the settings of the installation that is used every
  day. "The window opens by itself" (§6.4) would be just as untrue. So the AppImage asks first,
  before the phase, the waiter's lock and the notification, and returns `OTHER_INSTALL` at once: a
  dialog names the reason, exit 3.
- **Who holds the lock** (`PosixLock.holder_executable`): the pid in the lock file, accepted only
  when `/proc/locks` says that this pid has a lock on this inode, then `/proc/<pid>/exe`. Every
  version writes its pid there the moment it has the lock, so this works while the holder is still
  starting and has no socket, and for versions older than #137. A pid an earlier holder left
  behind, or one that was reused, is not confirmed by the kernel and names nobody. (The device
  number is not compared: btrfs gives another one in `/proc/locks` than `stat()`.)
- **Where that cannot tell** (a write that failed on a full disk, a system that hides `/proc/locks`),
  the listener of the socket is asked (`SO_PEERCRED`, then `/proc/<pid>/exe`). When neither can, the
  order of §6.4 stays: wait, and wake whatever answers.
- A program of another NAME is another kind: every AppImage runs `WhisperNib`, on its own mount.
- A source install's launch is unchanged: it waits for and wakes whatever runs, the AppImage included.
- **The notification in the AppImage** (§6.4, #138): `gdbus` / `notify-send` are the host's (the
  AppImage carries neither) and are started with a cleaned copy of the environment
  (`early_notice.host_environment`), because the claim runs before `prepare_frozen_environment()`
  cleans it. The icon is the file on the waiting launch's own mount.
- **An update** (`docs/linux-appimage.md`): the old program releases the lock, starts the new version
  and lives on until that one reports. The new version takes the lock, says `starting`, then
  `ready`, like any start. A click in between waits for it and brings its window up; a click that
  gets the lock first, in the second or two before the new version asks for it, IS the new version
  (the file has been replaced already) and reports in its place.

## 7. Update and restart hand-over

- **Restart** (`restart_app`): `cleanup()` now ends by releasing the lock (after the socket,
  hotkey, listener, typist and whisper-server are already closed), then quits and starts the
  next process. The new process either gets the lock at once or keeps retrying it inside its
  20 s window while the old one finishes exiting. That works even without the explicit
  release, because the kernel drops the lock when the old process ends.
- **Update** (Windows, `updater.install_and_exit`, #77): `cleanup()` releases the lock before
  the app starts msiexec and ends with `os._exit`; the MSI starts the new exe only after its
  install finished. By then the mutex is gone, closed in `cleanup()` or destroyed with the
  process. The new launch is primary on its first try. (Until 0.2.1 a helper script waited for
  the old PID instead.) The CI-only `--update-from-file` mode is headless and never claims it.
- **Exit** (`exit_app`) releases through the same `cleanup()`.

## 8. No deadlock, by construction

- The lock is only ever **tried**: `LOCK_NB` / `CreateMutexW`. Nothing waits on a mutex
  (`bInitialOwner` FALSE, no `WaitForSingleObject`) and no blocking `flock` is used.
- A waiting launch **holds nothing** while it retries. It has no lock (a lost attempt closes
  its fd or handle at once) and no server.
- The primary **never waits on a second launch**. It answers a line on its event loop with
  the existing 2 s per-client deadline.
- So there is no circular wait. Every loop in the waiting launch is bounded by
  `WAKE_TIMEOUT_S` and ends in one of three outcomes, never silently.
- **Liveness after a crash:** the kernel drops the lock (§3.1, §3.2), and a stale Unix socket
  file is removed by the next primary (`removeServer`, now safe).
- **Session scope:** on Linux the lock path is a function of the uid alone, so another uid
  never meets it and every launch of this uid does. On Windows it is a `Local\` (per-session)
  mutex named after the token's user.

## 9. Tests (tests/test_single_instance.py)

These run real processes where it matters.

**The race:** 40 launch pairs, both released on one wall-clock instant, end with exactly one
`PRIMARY` and the other `WOKE`, every time. The race is **proven, not assumed** (round 2, review
I1):
- every helper must have entered its spin before the start instant (the last 2 ms of the spin
  are busy-waiting);
- the two claims of a pair must start within 50 ms of each other. Measured skew: max 38.9 ms
  under load from sibling suites, typically 0–3 ms;
- a batch that misses either bound is rerun, up to 3 times. A wrong outcome is never rerun.
- **the primary of a pair stays until the test has read both outcomes** (#160; the helper's
  `--stay -1` serves until its stdin is closed). Before, it left after a fixed 3 s. A launch held
  up longer than that (a loaded machine that swaps) then found the lock free and became `PRIMARY`
  in its own right, a correct hand-over that the pair read as `[primary, primary]`: 3 times in
  about 380 full suites. Reproduced by stopping one helper of a pair at a time for 2.5 to 5 s
  (SIGSTOP, never both): 14 of 40 and 17 of 40 pairs; in all 17 pairs that were timed, the second
  `PRIMARY` came 0.03 s or more after the first launch had exited, never while it ran. With the
  primary kept: 0 of 80 under the same stalls. So a `[primary, primary]` from this test is now
  always two primaries at once. `test_a_raced_launch_held_up_longer_than_the_old_stay_still_wakes_its_primary`
  holds one launch 4.5 s and fails, with that same outcome, when the primary goes back to the
  fixed 3 s.

Measured against a deliberately non-atomic `exists()`-then-create lock (a local mutation, not
committed): the test fails at pair 0 or 1 on 4 of 4 runs.

**Other process tests:**
- SIGKILL of the holder, then the next launch is primary at once;
- a primary that holds the lock and listens but never runs its event loop makes a second
  launch report `NOT_RESPONDING` within the timeout plus 1.5 s;
- a primary that listens only after a 1.5 s startup is woken, not reported hung;
- a holder that exits without serving hands the lock to the waiting launch;
- **the environment test, through the production derivation** (reworded in round 3,
  review m8): two launches, one with `XDG_RUNTIME_DIR` and the other without it and with
  another `TMPDIR` and another `HOME`, give one `PRIMARY` and one `WOKE`, in sequence and
  raced both ways round.
  - These launches do **not** use the `WHISPERWRITER_IPC_NAME` override. They go through
    `default_posix_paths()`, with only the passwd home and the host identity replaced by the
    test seams (§5.1).
  - Round 2's version of this test set the override, so it never exercised the real rule (I3).
  - Measured against two local mutations, this test fails: round 1's `XDG_RUNTIME_DIR` lock
    path, and `_passwd_home` → `expanduser('~')`.
- **#137, a holder that says it is starting** (the helper holds the phase until the test sends
  a line, so no time is guessed):
  - a launch waits past the usual limit and then wakes the primary (`test_a_launch_during_a_slow_start_...`);
  - a start longer than the starting limit ends in `STILL_STARTING`, the holder untouched;
  - a holder that was ready and hangs, and one that starts and then hangs, end in `NOT_RESPONDING`
    by the usual limit (counted from the moment it said ready);
  - a holder killed while starting makes the waiting launch the primary;
  - a holder of an older version (pid only, never ready) is waited for as before;
  - a third and a fourth launch return `WAITING` at once while one waits.
  Unit tests cover the phase line (live and dead pid, no phase, garbage, a write that fails), the
  Windows markers against a fake `kernel32` (probe never creates, squatter, failures), and the
  claim loop with a fake clock. Each behaviour was broken once on purpose and a test failed
  (2026-12-16: the starting limit, reporting at the limit, the reset at ready, the waiter lock,
  a dead pid, a missing phase, the Windows close, `mark_ready` in `run()`).
- **#138, the early notification** (`tests/test_early_notice.py`, `NoticeClaimSpec`, and a process
  test with a stand-in `gdbus` that records its calls): on a fake clock, one notification after
  1.5 s and not before; none when the holder is ready sooner; none for a third launch (it does not
  even make one); closed when the holder says ready and at WOKE, STILL_STARTING, PRIMARY and a
  fail-open exception, and before the STILL_STARTING dialog; every failure silent. The Windows
  calls run against fake user32 / shell32 / kernel32 objects (struct size, the call order, the
  flags, the clean-up after a failure half way), the Linux command lines against a fake `Popen`
  (a hung daemon, the id, `notify-send`), the language by the saved setting and by both
  platforms' system lists, and a fresh interpreter checks the imports. Broken once each on purpose
  (2026-12-16): the delay, the once, the close in `finally`, the third launch, the close at ready,
  the swallowing of a failed show, the Windows `NIM_DELETE`, the Linux close, a top-level `ctypes`
  import, the saved language.
- the host: the same home seen from two host identities (two machine-ids) gives two
  primaries; with the same identity, a second launch is not primary.

**Unit tests:**
- `default_posix_paths()` under `os.environ` patched with `clear=True`, empty and with
  hostile `HOME`, `TMPDIR`, `XDG_RUNTIME_DIR`, `APPDATA`, `XDG_CONFIG_HOME` and `USER`: the
  result equals the derivation from `pwd` and `host_id()`. The `expanduser` mutation fails it.
- another uid, or another host, gets other files.
- the host tag is 12 hex digits, deterministic, and never contains the raw identity.
- `host_id()` order: `/etc/machine-id`, then the D-Bus copy (also when the first is empty or
  `uninitialized`), then `gethostname()`. A machine-id survives a host-name change.
- a socket path over 106 bytes moves to `/run/user/<uid>`, else there is no socket (one byte
  over the bound is checked).
- no passwd entry: `_passwd_home` falls back to `$HOME` and prints, and `ipc_name()` does not
  raise. With no `$HOME` either, there is no lock and no socket; `claim()` returns PRIMARY with
  "guard is off", and a spy shows nothing under the temp dir is created or opened.
- the seam variables are listed on the diagnostics page.
- `claim()` also fails open when building the lock raises (`KeyError`, `RuntimeError`), when
  trying it raises, and with a real unwritable config directory.
- the lock fd is not inheritable;
- the Windows path, with a fake kernel32 (including the closed-handle case of §3.2), and the
  user `DOMAIN\user` from fake secur32/advapi32. A call that "succeeds" with an empty name
  falls through to the next source (round 4, n1); the real `GetUserNameExW` gets
  `restype = c_ubyte`, because it returns `BOOLEAN`, not `BOOL`.
- `main`:
  - `show` answers `ok` first, end to end, and even when the window fails;
  - an absolute socket path gets its directory, and one whose directory cannot be made is
    reported and does not raise;
  - no passwd entry still gives a listening socket;
  - a guest opens no socket;
  - cleanup releases the lock;
  - the entry point claims before `prepare`, gives headless modes no guard, and a WOKE
    launch runs nothing else;
  - #57: `src/whisperwriter/main.py` run as `__main__` against a fake primary exits 0 without having
    loaded `transcription`, `ui.app_window`, `PySide6.QtWidgets`, `ctranslate2`,
    `faster_whisper` or `semantic_qt`; a launch that waits and then becomes the primary
    leaves no `QCoreApplication` behind, so a `QApplication` can be created.

The rc.8 spec test and spec text that pinned "no single-instance guard" are replaced by ones
that pin the guard (`docs/rewrite-specs/main.md` §1, §10, the entry point; and
`tests/rewrite_specs/test_main_spec.py`).
