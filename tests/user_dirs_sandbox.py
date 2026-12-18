# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A throwaway home for a test process, so nothing a test writes through the app's own paths
(app_paths.user_data_dir(): config, token-rate.bin, daily-stats.json ...) can reach the real
per-user folders.

tools/run_tests_parallel.py gives each shard such a home itself (tools.run_tests_parallel.
isolated_env, and says so in WW_TEST_SANDBOX). A run that does not go through it gets one here:
from tests/__init__.py for `python -m unittest tests.test_x`, and from tests/sandboxed.py, which
every test module imports first, for a module started directly (`cd tests && python -m unittest
test_x`, `python tests/test_x.py`). tests/test_user_dirs_guard.py checks that one of them applied,
tests/test_user_dirs_bootstrap.py that every module imports sandboxed.
"""
import atexit
import os
import shutil
import tempfile

SANDBOX_ENV = 'WW_TEST_SANDBOX'
# #48: the API key lives in the OS credential store, which HOME does not move. keyring reads this
# variable to choose its backend; `fail` raises NoKeyringError, so a test that applies a key lands
# in credentials.py's file fallback inside the sandbox, never in the developer's real store.
KEYRING_ENV = 'PYTHON_KEYRING_BACKEND'
KEYRING_BACKEND = 'keyring.backends.fail.Keyring'
# #142: a paste asks logind whether the screen is locked; a test must not get the developer's answer
SYSTEM_BUS_ENV = 'DBUS_SYSTEM_BUS_ADDRESS'
NO_SYSTEM_BUS = 'unix:path=/nonexistent/no-system-bus-in-tests'
# #49: nor the desktop's portal on the session bus (whisperwriter/wayland/portal.py); a test of it
# gives the code a fake
SESSION_BUS_ENV = 'DBUS_SESSION_BUS_ADDRESS'
NO_SESSION_BUS = 'unix:path=/nonexistent/no-session-bus-in-tests'
# #154: a source run asks GitHub for the models releases (the model lists), as an installed build
# does, so any test that shows a settings window with the real controllers would reach the real
# GitHub. urllib sends every request that is not for this machine to the proxy named here, a
# port nobody listens on (the discard port), and the ones for this machine (the tests' own
# servers) around it: a request to the outside fails at once and nothing leaves the computer.
# tools/run_tests_parallel.isolated_env sets the same values.
PROXY_ENVS = ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY')
NO_NETWORK_PROXY = 'http://127.0.0.1:9'
NO_PROXY_ENVS = ('no_proxy', 'NO_PROXY')
THIS_MACHINE = '127.0.0.1,localhost,::1'
# (environment variable, sub-directory), the same set as run_tests_parallel.ISOLATED_DIRS
HOMES = (('HOME', 'home'), ('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'),
         ('XDG_CACHE_HOME', 'cache'))
WINDOWS_HOMES = (('USERPROFILE', 'home'), ('APPDATA', 'appdata'), ('LOCALAPPDATA', 'localappdata'))


def install(environ=None):
    """Point the per-user folders at a fresh temp directory, unless a sandbox is already in
    place. Returns its path. Only HOME-like variables change; the X authority file stays the
    real one (pynput connects to $DISPLAY at import and would not find it under the new HOME)."""
    environ = os.environ if environ is None else environ
    existing = environ.get(SANDBOX_ENV)
    if existing and os.path.isdir(existing):
        return existing
    if 'XAUTHORITY' not in environ and 'HOME' in environ:
        xauthority = os.path.join(environ['HOME'], '.Xauthority')
        if os.path.isfile(xauthority):
            environ['XAUTHORITY'] = xauthority
    root = tempfile.mkdtemp(prefix='wwt-')
    for variable, sub in HOMES + (WINDOWS_HOMES if os.name == 'nt' else ()):
        path = os.path.join(root, sub)
        os.makedirs(path, mode=0o700, exist_ok=True)
        environ[variable] = path
    environ[SANDBOX_ENV] = root
    environ[KEYRING_ENV] = KEYRING_BACKEND
    environ[SYSTEM_BUS_ENV] = NO_SYSTEM_BUS
    environ[SESSION_BUS_ENV] = NO_SESSION_BUS
    for name in PROXY_ENVS:
        environ[name] = NO_NETWORK_PROXY
    for name in NO_PROXY_ENVS:
        environ[name] = THIS_MACHINE
    atexit.register(shutil.rmtree, root, True)
    return root
