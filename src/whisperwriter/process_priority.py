# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The start-up priority guard of the whole program (#100), and the Windows and Linux priority
constants and kernel32 prototypes that it shares with transcripts.priority (#79).

Stdlib only, and imported before anything heavy: main.py calls raise_startup_priority() right
after the single-instance claim, so the process is at normal priority before the GUI, the engine
and whisper-server exist. Task Scheduler starts a task at BelowNormal by default, and a child
inherits its parent's class, so a launch below normal is lifted to NORMAL on Windows (no
privilege needed). On Linux a positive nice is only reported: lowering it needs privileges.

It lives outside the transcripts package on purpose: importing it must load nothing of the
transcriber (test_transcripts_wiring pins that at start-up).

Every platform argument and call is injectable so the tests assert the exact calls without
touching a real scheduler.
"""
import ctypes
import os
import sys

NORMAL_PRIORITY_CLASS = 0x00000020
IDLE_PRIORITY_CLASS = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
PRIORITY_CLASS_NAMES = {IDLE_PRIORITY_CLASS: 'IDLE_PRIORITY_CLASS',
                        BELOW_NORMAL_PRIORITY_CLASS: 'BELOW_NORMAL_PRIORITY_CLASS'}
PRIO_PROCESS = 0        # os.PRIO_PROCESS; the constant does not exist on Windows


def win_kernel32():
    """kernel32 with the prototypes of the thread priority (#79) and the process class (#100)."""
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.GetCurrentThread.restype = ctypes.c_void_p
    k.GetCurrentThread.argtypes = []
    k.SetThreadPriority.restype = ctypes.c_int
    k.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.GetCurrentProcess.argtypes = []
    k.GetPriorityClass.restype = ctypes.c_uint32
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    k.SetPriorityClass.restype = ctypes.c_int
    k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    return k


def raise_startup_priority(platform=None, *, kernel32=None, getpriority=None):
    """
    The start-up guard (#100). Returns the one INFO line to log, or None.

    Windows: a process whose class is IDLE or BELOW_NORMAL is raised to NORMAL, which needs no
    privilege, so every child started after it (whisper-server, FFmpeg) inherits normal.
    Linux: a positive nice is only reported. Lowering a nice value needs privileges, so it is
    left as it is and the line says so.

    Never raises: a refusal or an OS error is reported in the returned line.
    """
    platform = sys.platform if platform is None else platform
    try:
        if platform == 'win32':
            kernel32 = kernel32 or win_kernel32()
            process = kernel32.GetCurrentProcess()
            current = kernel32.GetPriorityClass(process)
            if current == 0:
                return 'INFO process priority: the priority class could not be read; left as it is'
            if current not in (IDLE_PRIORITY_CLASS, BELOW_NORMAL_PRIORITY_CLASS):
                return None
            name = PRIORITY_CLASS_NAMES[current]
            if kernel32.SetPriorityClass(process, NORMAL_PRIORITY_CLASS):
                return (f'INFO process priority: started at {name} (0x{current:x}); raised to '
                        f'NORMAL_PRIORITY_CLASS, so the children started from now on are normal too')
            return (f'INFO process priority: started at {name} (0x{current:x}); could not be '
                    f'raised, so the children inherit that class')
        if platform.startswith('linux'):
            getpriority = getpriority or os.getpriority
            nice = getpriority(PRIO_PROCESS, 0)
            if nice > 0:
                return (f'INFO process priority: started with nice {nice}; the children inherit it. '
                        f'Lowering a nice value needs privileges, so it is left as it is')
    except (OSError, AttributeError) as e:
        return f'INFO process priority: not checked ({e})'
    return None
