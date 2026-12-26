# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tie a child process's lifetime to this app on Linux with PR_SET_PDEATHSIG.

The Linux counterpart of win_job.py. The whisper.cpp backend keeps a whisper-server child
holding the model in VRAM. A normal exit stops it (WhisperCppBackend.close, atexit), but a
SIGKILL or a crash of the app runs nothing, and the child keeps the GPU until something
else kills it (under the systemd unit the cgroup does; from a shortcut nothing does).

The child asks the kernel for a SIGKILL when its parent dies: prctl(PR_SET_PDEATHSIG,
SIGKILL) between fork and exec. Not SIGTERM: whisper-server looks at that only between two
requests, so in the middle of one it lived on for more than 20 s on a CPU, and an app started
again had two engines in memory (#270). Nobody waits for its answer any more. A normal stop
still begins with SIGTERM (WhisperCppServer.stop). Three properties of that call shape this module (they are
the prctl(2) man-page caveats, each checked against a real process in tests/test_pdeathsig.py):

1. The signal is sent when the parent THREAD that forked the child terminates, not when the
   parent process does. whisper-server is started from whichever thread is loading the
   engine: the short-lived 'engine-reload' worker, or a per-take QThread on a crash
   restart. Forked from one of those, the server would be killed as soon as that thread
   returned, with the app still running. So every spawn goes through ONE long-lived
   daemon thread (`_Spawner`) that only ends with the process.
2. The parent may already be dead when prctl runs, and then no signal ever comes. After
   setting it the child compares getppid() with the pid the app had before the fork, and
   exits if they differ.
3. The child is the only thread left after fork(), so `preexec_fn` runs in a
   multithreaded program (the subprocess docs warn it can deadlock). The function
   therefore does no imports and no allocation worth the name: the libc handle and the
   prctl prototype are resolved once, up front, and the body is one foreign call plus
   getppid().

Windows keeps win_job.py and macOS has no equivalent: `spawn` is a plain call there.
"""
import concurrent.futures
import ctypes
import os
import queue
import signal
import subprocess
import sys
from threading import Thread as _Thread   # bound now: a test that patches threading.Thread must not stop it

PR_SET_PDEATHSIG = 1
DEATH_SIGNAL = getattr(signal, 'SIGKILL', signal.SIGTERM)       # Windows has no SIGKILL, and no use for it here


def supported():
    """Whether this platform has PR_SET_PDEATHSIG."""
    return sys.platform.startswith('linux')


def _libc_prctl():
    libc = ctypes.CDLL(None, use_errno=True)
    prctl = libc.prctl
    prctl.restype = ctypes.c_int
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    return prctl


def make_preexec(parent_pid, sig=DEATH_SIGNAL, prctl=None, getppid=os.getppid, exit_=os._exit,
                 nice=None, setpriority=getattr(os, 'setpriority', None)):
    """
    The `preexec_fn` for the child: die with `sig` when the parent dies.

    Args:
        parent_pid (int): this app's pid, read BEFORE the fork. getppid() in the child
            returns the parent process's pid whichever thread forked it.
        prctl (callable | None): prctl(option, arg2, ...) -> int; libc's by default.
        getppid, exit_: injectable for the race-guard test.
        nice (int | None): also lower the child's priority by this much (#79: the batch
            transcriber's FFmpeg). The child is a single thread, so `setpriority(PRIO_PROCESS,
            0, nice)` is the child itself, not the spawner thread the parent forked from.
        setpriority: os.setpriority, injectable.

    Failing to set the signal or the nice is not fatal (the server still works, only the
    SIGKILL case is uncovered, or the child keeps normal priority), and nothing can be logged
    from here, so it just returns.
    """
    if prctl is None:
        prctl = _libc_prctl()
    signum = int(sig)

    def preexec():
        if nice is not None:
            try:
                setpriority(0, 0, nice)         # 0 = PRIO_PROCESS
            except OSError:
                pass
        if prctl(PR_SET_PDEATHSIG, signum, 0, 0, 0) != 0:
            return
        if getppid() != parent_pid:
            exit_(1)   # the parent died before the call above: no signal would ever come
    return preexec


class _Spawner:
    """One daemon thread that runs every spawn, so the PDEATHSIG parent thread outlives all callers."""

    def __init__(self):
        self._jobs = queue.SimpleQueue()
        self._thread = None

    def _loop(self):
        while True:
            fn, future = self._jobs.get()
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn())
            except BaseException as e:   # handed back to the caller, which re-raises it
                future.set_exception(e)

    def run(self, fn):
        # Not locked: the first spawn happens from one thread at a time in practice, and two
        # racing first calls would at worst start two spawner threads, both long-lived.
        if self._thread is None:
            thread = _Thread(target=self._loop, name='pdeathsig-spawner', daemon=True)
            thread.start()
            self._thread = thread
        future = concurrent.futures.Future()
        self._jobs.put((fn, future))
        return future.result()


_spawner = _Spawner()


def spawn(popen, *args, child_nice=None, **kwargs):
    """
    `popen(*args, **kwargs)`, with the child set to die when this process does.

    On Linux the call runs on the spawner thread with a PDEATHSIG `preexec_fn` added (and,
    when `child_nice` is given, the child's nice set by it); elsewhere it is exactly
    `popen(*args, **kwargs)` and `child_nice` is ignored (Windows takes its priority as a
    creation flag instead). Whatever `popen` raises (an OSError for a missing binary, say) is
    raised to the caller.
    """
    if not supported():
        return popen(*args, **kwargs)
    kwargs['preexec_fn'] = make_preexec(os.getpid(), nice=child_nice)
    return _spawner.run(lambda: popen(*args, **kwargs))
