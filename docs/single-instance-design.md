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
5. **The Linux whisper-server child is not tied to the app on a crash.** The spec asks to
   verify that a dead primary never leaves the GPU held.
   - **Windows:** verified by reading `win_job.py` and `whispercpp_backend.py`. The child is
     assigned to a `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` job whose only handle the app holds,
     and the kernel kills the job when the app dies.
   - **Linux:** the backend registers only `atexit(self.close)`. A SIGKILL of the primary
     therefore leaves whisper-server running, unless the app runs under the systemd unit, whose
     cgroup stops it. That gap was there before this change and is not changed by it.
     Reported, not fixed (out of scope).

## 5. The lock

### 5.1 Linux (and any non-Windows OS)

- Path: `$XDG_RUNTIME_DIR/<name>.lock` when `XDG_RUNTIME_DIR` is set and is a directory. That
  directory is per user, mode 0700 and a local tmpfs, per the XDG Base Directory spec.
  Otherwise `app_paths.user_data_dir()/<name>.lock` (`~/.config/WhisperWriter`). It is never
  in `/tmp`, where another user could pre-create or symlink the name.
- `<name>` is `correction_ipc.ipc_name()`, i.e. `whisperwriter-<uid>`, or the test override
  `WHISPERWRITER_IPC_NAME`. The lock and the socket always use one name, so a test instance
  never touches the real lock.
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

- `CreateMutexW(NULL, FALSE, "Local\\<name>")`, with `<name>` from `ipc_name()`
  (`whisperwriter-<USERNAME>`). Any `\` in it becomes `_`, because the docs forbid a backslash
  after the prefix.
- A handle with `GetLastError() == ERROR_ALREADY_EXISTS` means busy, and the handle is
  **closed at once** (§3.2).
- `NULL` with `ERROR_ACCESS_DENIED` means the name exists and belongs to someone else: busy.
- On success, the handle is kept in a module global and never closed until `release()` or
  process exit. `bInitialOwner` is FALSE: the mutex is used for its existence, never waited on,
  so no thread ownership or abandonment semantics are involved.

### 5.3 A lock that cannot be taken for an unexpected reason

Examples: the data directory is not writable, or `CreateMutexW` fails with some other error.
In that case the app **starts anyway** (fail-open) and prints one line saying the single-instance
guard is off. A guard that prevents WhisperWriter from starting at all is worse than the bug it
fixes.

## 6. The flow

### 6.1 A GUI launch

`single_instance.claim()` runs in `src/main.py`'s `__main__` path, before `WhisperWriterApp`
(and so before any model, tray or window). It loops until a deadline (`WAKE_TIMEOUT_S = 20`,
Chromium's figure):

1. **Try the lock.** If it is taken, return `PRIMARY` and build the app normally.
2. Otherwise, if there is no open connection, **try to connect** to the primary's socket
   (`ipc_name()`, a short wait). On success, send `show\n` once.
3. With a connection open, **wait briefly for the line `ok`**. If it arrives, return `WOKE`:
   exit 0 without loading anything. If the server closes the connection (an old primary
   shutting down), drop it and continue the loop.
4. Sleep 200 ms and repeat.

At the deadline the outcome is `NOT_RESPONDING`. The launch shows a themed `semantic_qt.Modal`:

- header 「WhisperWriter 已在執行但沒有回應」 (English source: *WhisperWriter is already
  running but not responding*);
- body 「它可能還在啟動（正在載入模型），請稍候再試一次。如果一直如此，請在工作管理員（Linux 上用 kill）
  結束 WhisperWriter，再重新開啟。」.

It then exits with status 3. It **never kills the other process**. Both texts go through the
app's catalogue (context `main`, `translations/whisperwriter_zh_TW.ts`).

The primary's side is one more request on the existing correction socket: `show` calls
`show_window()` (the window's `bring_to_front()`), then writes `ok\n` before the existing
`disconnectFromServer()`. Qt flushes pending writes before closing. `open` and `toggle` are
unchanged, and so is `bin/whisper-correct`.

A Qt application object is needed for the socket and for the dialog. `claim()` makes one
(`QApplication.instance() or QApplication(sys.argv)`) only when it first needs a socket. A
launch that gets the lock on the first try creates nothing. `WhisperWriterApp.__init__`
reuses an existing application object instead of creating a second one.

`systemd/whisperwriter.service` has `Restart=on-failure`. If the unit starts while another
copy hangs, exit status 3 would restart it every 5 s, with a new dialog each time. So the unit
gets `RestartPreventExitStatus=3`. A `WOKE` launch exits 0, which `on-failure` never restarts.

Why 20 s: during the primary's own startup, the second launch cannot get an answer until the
primary's event loop runs. A single bounded wait cannot tell "slow startup" from "hung". So the
message says both ("may still be starting … try again") rather than claiming a hang it cannot
prove.

### 6.2 Headless modes: no guard at all

- `--selftest` and `--update-check` return before the guard, exactly as today (CI runs them
  next to nothing or next to a running app).

### 6.3 `--replay`: a guest

Any argument list containing `--replay` (and so `--replay-exit`, which needs it) runs as a
**guest**. It takes no lock and skips `start_ipc_server()` with one printed line, so a replay
next to the real app neither blocks nor is blocked, and does not steal its socket.
`--debug-trace` alone is an ordinary run and is guarded.

## 7. Update and restart hand-over

- **Restart** (`restart_app`): `cleanup()` now ends by releasing the lock (after the socket,
  hotkey, listener, typist and whisper-server are already closed), then quits and starts the
  next process. The new process either gets the lock at once or keeps retrying it inside its
  20 s window while the old one finishes exiting. That works even without the explicit
  release, because the kernel drops the lock when the old process ends.
- **Update** (Windows, `updater.launch_helper`): the PowerShell helper waits for the old PID
  to exit before msiexec runs and the new exe is started. By then the mutex is gone, closed in
  `cleanup()` or destroyed with the process. The new launch is primary on its first try.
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
- **Session scope:** the uid or user name is in the name, and the per-user lock path keeps
  another logged-in user's instance irrelevant.

## 9. Tests (tests/test_single_instance.py)

These run real processes where it matters:
- dozens of near-simultaneous launch pairs (both released on one wall-clock instant) end with
  exactly one `PRIMARY`, and the other `WOKE`, every time;
- SIGKILL of the holder, then the next launch is primary;
- a primary that holds the lock and listens but never runs its event loop makes a second
  launch report `NOT_RESPONDING` within a bounded time;
- a lock under another user's name or directory does not block;
- the lock fd is not inheritable;
- the Windows path, with a fake kernel32 (including the closed-handle case of §3.2);
- `main`: `show` answers `ok` end to end, a guest opens no socket, cleanup releases the lock,
  and the entry point gives headless modes no guard.

The rc.8 spec test and spec text that pinned "no single-instance guard" are replaced by ones
that pin the guard (`docs/rewrite-specs/main.md` §1, §10, the entry point; and
`tests/rewrite_specs/test_main_spec.py`).
