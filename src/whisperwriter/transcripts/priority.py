# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Low CPU priority for the offline transcriber's batch work (#79).

A file transcript can run for an hour, and dictation shares the CPU (and, with the whisper.cpp
backend, the machine) with it. Two things are lowered, both by default and both switched off
together by `misc.transcripts_low_priority`:

* the FFmpeg child: nice 10 on Linux (applied in the child between fork and exec, see
  pdeathsig.make_preexec), BELOW_NORMAL_PRIORITY_CLASS on Windows (a creation flag);
* the job's own worker thread: a per-thread nice on Linux (setpriority on the thread's tid,
  which Linux treats as a thread, not the whole process) and THREAD_PRIORITY_BELOW_NORMAL on
  Windows. Called from inside the thread; it cannot be raised again, which is fine for a
  thread that ends with its job.

This is CPU only. Neither call reaches the GPU: that is what the engine gate's "dictation
first" rule (engine_gate.py) is for. A whisper.cpp server is its own process and keeps its
priority; the worker thread's nice covers the Python-side work (decoding, cutting, the
faster-whisper CPU inference run on that thread).

Every platform argument and call is injectable so the tests assert the exact flags without
touching a real scheduler.
"""
import ctypes
import os
import sys
import threading

LINUX_NICE = 10
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
THREAD_PRIORITY_BELOW_NORMAL = -1
PRIO_PROCESS = 0        # os.PRIO_PROCESS; the constant does not exist on Windows


def child_creationflags(platform=None):
    """The Popen creation flag for a low-priority child: nonzero on Windows only."""
    platform = sys.platform if platform is None else platform
    return BELOW_NORMAL_PRIORITY_CLASS if platform == 'win32' else 0


def child_nice(platform=None):
    """The nice for a low-priority child: Linux only (None elsewhere)."""
    platform = sys.platform if platform is None else platform
    return LINUX_NICE if platform.startswith('linux') else None


def _kernel32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.GetCurrentThread.restype = ctypes.c_void_p
    k.GetCurrentThread.argtypes = []
    k.SetThreadPriority.restype = ctypes.c_int
    k.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
    return k


def lower_current_thread(platform=None, *, setpriority=None, native_id=None, kernel32=None):
    """
    Lower the CPU priority of the calling thread. Returns whether it was lowered.

    A refusal is not an error (the job still runs, at normal priority): it returns False.
    """
    platform = sys.platform if platform is None else platform
    try:
        if platform.startswith('linux'):
            setpriority = setpriority or os.setpriority
            native_id = native_id or threading.get_native_id
            setpriority(PRIO_PROCESS, native_id(), LINUX_NICE)
            return True
        if platform == 'win32':
            kernel32 = kernel32 or _kernel32()
            return bool(kernel32.SetThreadPriority(kernel32.GetCurrentThread(),
                                                   THREAD_PRIORITY_BELOW_NORMAL))
    except (OSError, AttributeError):
        return False
    return False
