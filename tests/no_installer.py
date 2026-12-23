# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A test process never starts the real Windows installer.

A worker that outlived its test's stand-in for updater.launch_installer called the real one. So the
two places where a process is really started refuse msiexec: subprocess.Popen, and the shell call of
run_as_admin (elevation). They lie below everything the tests replace: a test with its own `popen` or
`system` does not come here, and the end of a mock.patch puts the refusing original back.

tests/sandboxed.py calls install(), so it holds for the whole process of every test module. It does
not reach a Python that a test starts itself. The program knows nothing of it.
"""
import importlib.machinery
import os
import re
import subprocess
import sys

SHELL_MODULE = 'whisperwriter.run_as_admin'
INSTALLER = re.compile(r'(^|[\\/"\s])msiexec(\.exe)?($|["\s])', re.IGNORECASE)


class InstallerRefused(AssertionError):
    """Not an OSError, which the program expects from a start that fails."""


def refuse_installer(program):
    if INSTALLER.search(os.fsdecode(program)):
        raise InstallerRefused(
            f'this is a test process (pid {os.getpid()}: {" ".join(sys.argv)[:200]}); it does not start '
            f'the real installer {os.fsdecode(program)!r}. Give the code a stand-in, and end the '
            'worker before the stand-in goes (tests/updater_support.py)')


def _guard(owner, name, program_of):
    original = getattr(owner, name)
    if getattr(original, 'refuses_installer', False):
        return

    def guarded(self, *args, **kwargs):
        refuse_installer(program_of(*args, **kwargs))
        return original(self, *args, **kwargs)
    guarded.refuses_installer = True
    setattr(owner, name, guarded)


def _popen_program(args, bufsize=-1, executable=None, *_more, **_kwargs):
    if executable is not None:
        return executable
    if isinstance(args, (str, bytes, os.PathLike)):
        return args
    return args[0] if isinstance(args, (list, tuple)) and args else ''


def _guard_shell(module):
    _guard(module._Win32, '_shell_execute', lambda _verb, exe, *_more, **_kwargs: exe)


class _ShellFinder:
    """Guards run_as_admin when it is imported, also a second time: sandboxed.py comes before
    every module of the program."""

    @staticmethod
    def find_spec(name, path=None, _target=None):
        if name != SHELL_MODULE:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is not None:
            load = spec.loader.exec_module

            def exec_module(module):
                load(module)
                _guard_shell(module)
            spec.loader.exec_module = exec_module
        return spec


def install():
    _guard(subprocess.Popen, '__init__', _popen_program)
    if not any(getattr(finder, '__name__', '') == '_ShellFinder' for finder in sys.meta_path):
        sys.meta_path.insert(0, _ShellFinder)       # (imported as tests.no_installer too)
    if SHELL_MODULE in sys.modules:
        _guard_shell(sys.modules[SHELL_MODULE])
