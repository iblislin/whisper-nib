# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What can be asked of Windows Installer while the program still runs (#211).

msiexec ends without running our package when another installation is under way (1618) or when the
file cannot be opened as a package (1619, 1620). By then the program has ended for the update, and
nothing of the package starts it again. So both are asked before.

Windows only; elsewhere nothing is busy and every package is good. Cheap, but `package_error` opens
the file: not on the GUI thread.
"""
import sys

# Windows Installer holds it while it works on an InstallExecuteSequence, and answers 1618 meanwhile
# (https://learn.microsoft.com/en-us/windows/win32/msi/-msiexecute-mutex).
MUTEX = 'Global\\_MSIExecute'
SYNCHRONIZE = 0x00100000
ERROR_ACCESS_DENIED = 5
# What an update waits for another installation at the most. The name can also exist without one: any
# program may hold it (Microsoft's own sample for waiting does). A real 1618 is told afterwards.
WAIT_S = 600


class _Win32:
    def open_mutex(self, name):
        """0 when the mutex `name` exists, else the Windows error."""
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.OpenMutexW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenMutexW(SYNCHRONIZE, False, name)
        if not handle:
            return ctypes.get_last_error()
        kernel.CloseHandle(handle)
        return 0

    def verify_package(self, path):
        import ctypes
        return ctypes.WinDLL('msi').MsiVerifyPackageW(ctypes.c_wchar_p(path))


def _default_system():
    return _Win32() if sys.platform == 'win32' else None


def installer_busy(system=None):
    """Whether another installation is running. A mutex that may not be opened exists, so that is a
    yes; every other error, and any fault of the question itself, is a no: the update goes on."""
    system = system or _default_system()
    if system is None:
        return False
    try:
        return system.open_mutex(MUTEX) in (0, ERROR_ACCESS_DENIED)
    except Exception as error:      # noqa: BLE001 -- see above
        print(f'updater: could not ask whether another installation runs: {error!r}')
        return False


def package_error(path, system=None):
    """The Windows error with which Windows Installer cannot open `path` as a package (1619, 1620),
    0 when it can, or when that cannot be asked."""
    system = system or _default_system()
    if system is None:
        return 0
    try:
        return int(system.verify_package(path))
    except Exception as error:      # noqa: BLE001 -- as in installer_busy
        print(f'updater: could not ask whether {path} is a package: {error!r}')
        return 0


class BusyWait:
    """`blocks()`: whether an update still waits for another installation: at most WAIT_S in one go,
    then it goes on until the other one has ended."""

    def __init__(self, busy=installer_busy, clock=None):
        import time
        self._busy, self._clock = busy, clock or time.monotonic
        self.begin()

    def begin(self):
        """A new update: it waits WAIT_S of its own."""
        self._since, self._told = None, False

    def blocks(self):
        if not self._busy():
            self.begin()
            return False
        if self._since is None:
            self._since = self._clock()
        if self._clock() - self._since < WAIT_S:
            return True
        if not self._told:
            self._told = True
            print(f'updater: another installation for more than {WAIT_S} s; the update goes on')
        return False
