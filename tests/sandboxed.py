# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Importing this module puts the process in the user-dirs sandbox (tests/user_dirs_sandbox.py):
HOME, XDG_*, APPDATA ... point into a throwaway directory, unless a sandbox is already there
(the parallel runner's shard, or tests/__init__.py).

Every test module imports it before anything else of the project, so the sandbox exists however
the module is started -- `python -m unittest test_x` from tests/ (no package import, so no
tests/__init__.py), `python -m unittest tests.test_x`, `python tests/test_x.py`, `discover -s tests`
without `-t .`. tests/test_user_dirs_bootstrap.py checks that each test module does, and that
this is enough in each of those invocations.

    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import sandboxed  # noqa: E402,F401

(a module in a sub-directory of tests/ puts the parent of its own directory on the path).

It also makes the process refuse to start the real Windows installer (tests/no_installer.py),
and a modal that a test did not expect fail that test (tests/modal_guard.py).
"""
try:
    from . import modal_guard, no_installer, user_dirs_sandbox      # imported as tests.sandboxed
except ImportError:
    # a top-level module, tests/ on sys.path
    import modal_guard, no_installer, user_dirs_sandbox  # noqa: E401

ROOT = user_dirs_sandbox.install()
no_installer.install()
modal_guard.install()
