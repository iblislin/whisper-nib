# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tie a child process's lifetime to this app on Windows with a Job Object.

The whisper.cpp backend keeps a whisper-server.exe child holding the model in VRAM. A normal
exit stops it (WhisperCppBackend.close, atexit), but a crash or a Task Manager "End task"
runs neither, and Windows -- unlike systemd's cgroup on Linux -- leaves the child running.

So the child is assigned to a job created with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. This
process holds the only handle to that job (it is never closed and is not inheritable), and
when the process ends for any reason the kernel closes the handle, closes the job and kills
every process in it.

Each server also gets a job of its own, inside that one (#573). The user's server_path may be a
.bat: ending the started process ends cmd.exe and leaves the server that it started. Stopping a
server therefore ends its job: every process in it, also one whose parent is gone, and no other,
as no pid is used. The process is started suspended and resumed once it is in both jobs, so that
it cannot start a process before that.

The structures are declared with fixed-size ctypes so they can be built and size-checked
on Linux in the tests; the kernel32 calls happen only on Windows.
"""
import ctypes
import sys
import time

JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9   # JobObjectExtendedLimitInformation
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS = 1
CREATE_SUSPENDED = 0x00000004


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
        'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('PerProcessUserTimeLimit', ctypes.c_int64),
        ('PerJobUserTimeLimit', ctypes.c_int64),
        ('LimitFlags', ctypes.c_uint32),
        ('MinimumWorkingSetSize', ctypes.c_size_t),
        ('MaximumWorkingSetSize', ctypes.c_size_t),
        ('ActiveProcessLimit', ctypes.c_uint32),
        ('Affinity', ctypes.c_size_t),          # ULONG_PTR
        ('PriorityClass', ctypes.c_uint32),
        ('SchedulingClass', ctypes.c_uint32),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('BasicLimitInformation', JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ('IoInfo', IO_COUNTERS),
        ('ProcessMemoryLimit', ctypes.c_size_t),
        ('JobMemoryLimit', ctypes.c_size_t),
        ('PeakProcessMemoryUsed', ctypes.c_size_t),
        ('PeakJobMemoryUsed', ctypes.c_size_t),
    ]


class JOBOBJECT_BASIC_ACCOUNTING_INFORMATION(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int64) for name in (
        'TotalUserTime', 'TotalKernelTime', 'ThisPeriodTotalUserTime', 'ThisPeriodTotalKernelTime')] + [
        (name, ctypes.c_uint32) for name in (
            'TotalPageFaultCount', 'TotalProcesses', 'ActiveProcesses', 'TotalTerminatedProcesses')]


def kill_on_close_limits():
    """The limit block that makes closing the job kill its processes."""
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    return info


_job = None   # the app-wide job handle; deliberately never closed


def _kernel32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    handle = ctypes.c_void_p
    k.CreateJobObjectW.restype = handle
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k.SetInformationJobObject.restype = ctypes.c_int
    k.SetInformationJobObject.argtypes = [handle, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k.AssignProcessToJobObject.restype = ctypes.c_int
    k.AssignProcessToJobObject.argtypes = [handle, handle]
    k.IsProcessInJob.restype = ctypes.c_int
    k.IsProcessInJob.argtypes = [handle, handle, ctypes.POINTER(ctypes.c_int)]
    k.TerminateJobObject.restype = ctypes.c_int
    k.TerminateJobObject.argtypes = [handle, ctypes.c_uint]
    k.QueryInformationJobObject.restype = ctypes.c_int
    k.QueryInformationJobObject.argtypes = [handle, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
                                            ctypes.c_void_p]
    k.CloseHandle.restype = ctypes.c_int
    k.CloseHandle.argtypes = [handle]
    return k


def _ntdll():
    n = ctypes.WinDLL('ntdll')
    n.NtResumeProcess.restype = ctypes.c_long
    n.NtResumeProcess.argtypes = [ctypes.c_void_p]
    return n


def _last_error():
    return ctypes.get_last_error() if hasattr(ctypes, 'get_last_error') else 0


def _new_job(kernel32):
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(f'CreateJobObjectW failed (error {_last_error()})')
    info = kill_on_close_limits()
    if not kernel32.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                                            ctypes.byref(info), ctypes.sizeof(info)):
        error = _last_error()
        kernel32.CloseHandle(job)
        raise OSError(f'SetInformationJobObject failed (error {error})')
    return job


def app_job(kernel32):
    """Create (once) the kill-on-close job this process owns."""
    global _job
    if _job is None:
        _job = _new_job(kernel32)
    return _job


def bind_to_app(proc, kernel32=None):
    """
    Put a subprocess.Popen child into the app's kill-on-close job.

    Returns:
        bool: True if bound; False on a platform without job objects (nothing to do there).

    Raises:
        OSError: a Windows API call failed; the child keeps running unbound.
    """
    if kernel32 is None:
        if sys.platform != 'win32':
            return False
        kernel32 = _kernel32()
    job = app_job(kernel32)
    if not kernel32.AssignProcessToJobObject(job, int(proc._handle)):
        raise OSError(f'AssignProcessToJobObject failed (error {_last_error()})')
    return True


def in_app_job(proc, kernel32=None):
    """Whether `proc` is in the app's job (None where that cannot be asked)."""
    if _job is None:
        return False
    if kernel32 is None:
        if sys.platform != 'win32':
            return None
        kernel32 = _kernel32()
    result = ctypes.c_int(0)
    if not kernel32.IsProcessInJob(int(proc._handle), _job, ctypes.byref(result)):
        return None
    return bool(result.value)


class ServerJob:
    """The job of one server: the started process and everything that it starts."""

    def __init__(self, handle, kernel32):
        self._handle = handle
        self._kernel32 = kernel32

    def end(self, wait_s):
        """
        End every process of the job and close it, once. Waits at most `wait_s` until the job counts
        none, so that a server that still holds its model is not beside the next one. (The system
        takes a process off its list a few ms after that: 6 to 18 ms on Windows 11.)

        Returns:
            bool: False when one of them did not end in that time.
        """
        handle, self._handle = self._handle, None
        if handle is None:
            return True
        until = time.monotonic() + wait_s
        try:
            self._kernel32.TerminateJobObject(handle, 1)
            info = JOBOBJECT_BASIC_ACCOUNTING_INFORMATION()
            while self._kernel32.QueryInformationJobObject(
                    handle, JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS, ctypes.byref(info),
                    ctypes.sizeof(info), None) and info.ActiveProcesses:
                if time.monotonic() >= until:
                    return False
                time.sleep(0.01)
            return True
        finally:
            self._kernel32.CloseHandle(handle)


def server_job(proc, kernel32=None):
    """
    Put a subprocess.Popen child into a new job of its own. Call it after bind_to_app(): a job that
    is still empty nests inside the app's, the other order is refused for the second server.

    Returns:
        ServerJob | None: None on a platform without job objects.

    Raises:
        OSError: a Windows API call failed.
    """
    if kernel32 is None:
        if sys.platform != 'win32':
            return None
        kernel32 = _kernel32()
    job = _new_job(kernel32)
    if not kernel32.AssignProcessToJobObject(job, int(proc._handle)):
        error = _last_error()
        kernel32.CloseHandle(job)
        raise OSError(f'AssignProcessToJobObject failed (error {error})')
    return ServerJob(job, kernel32)


def start_flags():
    """The Popen creation flags for a process that gets a job before it runs."""
    return CREATE_SUSPENDED if sys.platform == 'win32' else 0


def resume(proc, ntdll=None):
    """
    Let a process that was started with start_flags() run.

    Raises:
        OSError: the system refused; the process stays suspended.
    """
    if ntdll is None:
        if sys.platform != 'win32':
            return
        ntdll = _ntdll()
    status = ntdll.NtResumeProcess(int(proc._handle))
    if status < 0:
        raise OSError(f'NtResumeProcess failed (status {status & 0xffffffff:#x})')
