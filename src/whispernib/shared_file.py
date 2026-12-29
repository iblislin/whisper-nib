# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A file opened to read so that nobody has to wait for us. Python's `open` asks Windows for no FILE_SHARE_DELETE: as
long as such a file is open, or mapped with `mmap`, nobody can rename, replace or delete it. Two owners met that:

- an input method that saves its words (`input_method_words.py`): the word that the person just taught was lost;
- Windows Installer (#130, #533): it then leaves the deletion of the old file to the next restart, the new version
  finds the same bytes at that path and keeps them, and the restart deletes them.

So a file of the program's own folder that stays open or mapped is opened here (`char_ngram.py`, `lexicon.py`).
The self-test of the built program looks for others (`install_files.held_files`).
"""
import os
import sys

GENERIC_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL = 0x80000000, 3, 0x80
SHARE_ALL = 0x1 | 0x2 | 0x4     # FILE_SHARE_READ, _WRITE and _DELETE


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    return k


def open_shared(path, platform=None, kernel32=None):
    """`path` opened to read, so that its owner can meanwhile write it, replace it and delete it."""
    if (platform or sys.platform) != 'win32':
        return open(path, 'rb')
    import ctypes
    import msvcrt
    handle = (kernel32 or _kernel32()).CreateFileW(path, GENERIC_READ, SHARE_ALL, None, OPEN_EXISTING,
                                                   FILE_ATTRIBUTE_NORMAL, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), 'rb')
