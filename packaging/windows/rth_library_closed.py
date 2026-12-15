# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
PyInstaller run-time hook (whisperwriter.spec, `runtime_hooks`): the program must never keep
_internal\\base_library.zip open (#130; whisperwriter/install_files.py says why).

It has to be a run-time hook and not a call in main.py. PyInstaller's own hook for setuptools runs
before main.py and asks for setuptools' version through importlib.metadata, which opens the zip and
keeps it open for the life of the process (traced in the frozen 0.3.0 and caught by the selftest of
the first 0.3.1-rc.3 build). PyInstaller runs the hooks named in the spec before its own.

A start must not fail because of this, so an error is swallowed here; the selftest's
`library_held` then fails the Windows build (ci.check_library_not_held).
"""
try:
    from whisperwriter.install_files import leave_library_closed
    leave_library_closed()
except Exception:
    pass
