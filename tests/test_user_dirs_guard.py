# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests never touch the user's real data: every per-user folder the app resolves
(app_paths.user_data_dir() and the files in it, ~) lies inside a throwaway sandbox for the
whole test process. tools/run_tests_parallel.py gives each shard one (WW_TEST_SANDBOX), and
tests/__init__.py gives one to `python -m unittest tests.test_x` -- the run that once appended
tens of thousands of tokens/s to the real token-rate.bin -- and tests/sandboxed.py, imported
first by every test module, gives one to a module started directly.

This module fails when it runs with no sandbox, which means a test module that does not import
`sandboxed` (tests/test_user_dirs_bootstrap.py names it) or a runner that bypasses both.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_user_dirs_guard
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402

HOW = ('no test sandbox: every test module must start with `import sandboxed` (tests/sandboxed.py), '
       'or run the suite with tools/run_tests_parallel.py')


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return os.path.commonpath([path, root]) == root


class UserDirsAreASandbox(unittest.TestCase):
    def setUp(self):
        self.root = os.environ.get('WW_TEST_SANDBOX')
        self.assertTrue(self.root, HOW)
        self.assertTrue(os.path.isdir(self.root), f'{self.root} is not a directory')

    @unittest.skipUnless(os.name == 'posix', 'the account database is POSIX')
    def test_the_sandbox_is_not_the_accounts_real_home(self):
        import pwd
        real_home = pwd.getpwuid(os.getuid()).pw_dir
        self.assertFalse(inside(self.root, real_home), f'{self.root} is inside {real_home}')
        self.assertFalse(inside(real_home, self.root), f'{real_home} is inside {self.root}')

    def test_home_and_xdg_homes_are_inside_it(self):
        for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
            self.assertTrue(inside(os.environ[name], self.root), f'{name}={os.environ[name]}')
        self.assertTrue(inside(os.path.expanduser('~'), self.root))

    def test_no_test_can_reach_the_real_credential_store(self):
        # #48: the app keeps API keys in the OS credential store; a settings test that applied a
        # key would otherwise write the developer's real Secret Service / Credential Manager
        # (HOME is not what that store is keyed by). The `fail` backend raises NoKeyringError, so
        # credentials.py falls back to its file inside the sandbox.
        import keyring
        self.assertEqual(os.environ.get('PYTHON_KEYRING_BACKEND'), 'keyring.backends.fail.Keyring')
        self.assertEqual(type(keyring.get_keyring()).__module__, 'keyring.backends.fail')

    @unittest.skipUnless(sys.platform == 'linux', 'logind is Linux')
    def test_no_test_gets_an_answer_from_the_real_logind(self):
        # #142: a paste in a test would be refused while the developer's screen is locked
        from whisperwriter import session_lock
        with self.assertRaises(OSError):
            session_lock._ask_logind()

    def test_no_test_can_reach_the_real_github_or_any_host_outside_this_machine(self):
        # #154: a source run asks GitHub for the model lists, so a settings window shown in a
        # test would reach the real one. A request to the outside goes to a proxy that nobody
        # listens on and fails at once; one to this machine (a test's own server) is untouched.
        import http.server
        import threading
        import urllib.error
        import urllib.request
        from whisperwriter import updater

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header('Content-Length', '2')
                self.end_headers()
                self.wfile.write(b'ok')

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for host in ('localhost', '127.0.0.1'):         # the control: this machine is reachable
            url = f'http://{host}:{server.server_address[1]}/'
            with updater.default_opener().open(url, timeout=10) as r:
                self.assertEqual(r.read(), b'ok')
        for url in ('https://api.github.com/repos/iblislin/whisper-nib/releases/tags/x',
                    'http://192.0.2.1/'):
            with self.assertRaises(urllib.error.URLError) as raised:
                updater.default_opener().open(urllib.request.Request(url), timeout=10)
            self.assertIn('Connection refused', str(raised.exception), url)

    def test_every_per_user_file_of_the_app_is_inside_it(self):
        for name in ('user_data_dir', 'load_times_path', 'daily_stats_path', 'token_rate_path',
                     'ui_state_path', 'default_log_dir', 'user_profiles_dir'):
            path = getattr(app_paths, name)()
            self.assertTrue(inside(path, self.root), f'app_paths.{name}() = {path}')


class TheSandboxMakers(unittest.TestCase):
    """The two things that produce the sandbox, on a private environment (never os.environ)."""

    def test_install_moves_the_homes_into_a_fresh_directory(self):
        import shutil
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import user_dirs_sandbox
        environ = {'HOME': '/nonexistent-real-home'}
        root = user_dirs_sandbox.install(environ)
        self.addCleanup(shutil.rmtree, root, True)
        self.assertEqual(environ['WW_TEST_SANDBOX'], root)
        self.assertEqual(environ['PYTHON_KEYRING_BACKEND'], 'keyring.backends.fail.Keyring')
        self.assertEqual([environ[n] for n in ('http_proxy', 'HTTPS_PROXY')], ['http://127.0.0.1:9'] * 2)
        self.assertEqual(environ['no_proxy'], '127.0.0.1,localhost,::1')       # #154
        for name in ('HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
            self.assertTrue(inside(environ[name], root), name)
            self.assertTrue(os.path.isdir(environ[name]), name)

    def test_install_keeps_a_sandbox_that_is_already_there(self):
        import tempfile
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import user_dirs_sandbox
        with tempfile.TemporaryDirectory() as root:
            environ = {'HOME': root, 'WW_TEST_SANDBOX': root}
            self.assertEqual(user_dirs_sandbox.install(environ), root)
            self.assertEqual(environ, {'HOME': root, 'WW_TEST_SANDBOX': root})

    def test_the_parallel_runner_names_each_shards_sandbox(self):
        sys.path.insert(0, os.path.join(REPO, 'tools'))
        import run_tests_parallel
        with __import__('tempfile').TemporaryDirectory() as root:
            env = run_tests_parallel.isolated_env({'HOME': '/nonexistent-real-home'}, root)
            self.assertEqual(env['WW_TEST_SANDBOX'], root)
            self.assertEqual(env['PYTHON_KEYRING_BACKEND'], 'keyring.backends.fail.Keyring')
            self.assertEqual([env[n] for n in ('http_proxy', 'HTTPS_PROXY')], ['http://127.0.0.1:9'] * 2)
            self.assertEqual(env['NO_PROXY'], '127.0.0.1,localhost,::1')        # #154
            self.assertTrue(inside(env['HOME'], root))


if __name__ == '__main__':
    unittest.main()
