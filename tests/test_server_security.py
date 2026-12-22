# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Security behaviour of the remote transcription server (issue #17): fail-closed start-up,
constant-time key comparison, a key file that is never world-readable, and an explicit
announcement when a key is generated.

server.py needs fastapi and faster-whisper, which are not part of the app's own environment,
so the tests import the REAL server.py with small stand-ins for those two packages. No test
prints or asserts a key value: keys are random, temporary, and only lengths and modes are
checked.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_server_security
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(REPO, 'server')
SERVER_PY = os.path.join(SERVER_DIR, 'server.py')
SERVE_SH = os.path.join(SERVER_DIR, 'serve.sh')


class _HTTPException(Exception):
    def __init__(self, status_code, detail=None):
        super().__init__(status_code, detail)
        self.status_code = status_code
        self.detail = detail


class _FakeApp:
    """Just enough of FastAPI for the decorators in server.py to be no-ops."""

    def get(self, *_a, **_k):
        return lambda fn: fn

    post = get


def _fake_modules():
    fastapi = types.ModuleType('fastapi')
    fastapi.FastAPI = _FakeApp
    fastapi.Form = lambda *_a, **_k: None
    fastapi.Header = lambda *_a, **_k: None
    fastapi.UploadFile = object
    fastapi.HTTPException = _HTTPException
    responses = types.ModuleType('fastapi.responses')
    responses.PlainTextResponse = str
    fastapi.responses = responses
    fw = types.ModuleType('faster_whisper')
    fw.WhisperModel = lambda *_a, **_k: object()
    return {'fastapi': fastapi, 'fastapi.responses': responses, 'faster_whisper': fw}


def _read(path):
    with open(path) as f:
        return f.read()


@contextlib.contextmanager
def _env(**values):
    """Set (or, with None, remove) environment variables for the duration."""
    saved = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def import_server(key_file, allow_no_auth=None):
    """Import the real server.py with `key_file` as its key file; raises what start-up raises."""
    with _env(API_KEY_FILE=key_file, ALLOW_NO_AUTH=allow_no_auth), \
            mock.patch.dict(sys.modules, _fake_modules()), \
            mock.patch.object(sys, 'path', [SERVER_DIR] + sys.path):
        spec = importlib.util.spec_from_file_location('whisper_server_under_test', SERVER_PY)
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        finally:
            sys.modules.pop('keyauth', None)
        return module


class _TmpDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name

    def key_file(self, content=None):
        path = os.path.join(self.dir, 'api_key')
        if content is not None:
            with open(path, 'w') as f:
                f.write(content)
        return path


class FailClosedTests(_TmpDirCase):
    """Fix 1: no key (missing or empty file) means no start, unless ALLOW_NO_AUTH=1."""

    def test_missing_key_file_refuses_to_start(self):
        with self.assertRaises(SystemExit) as ctx:
            import_server(self.key_file())
        self.assertIn('ALLOW_NO_AUTH', str(ctx.exception))

    def test_empty_key_file_refuses_to_start(self):
        for content in ('', '\n', '  \n\n'):
            with self.subTest(content=content), self.assertRaises(SystemExit):
                import_server(self.key_file(content))

    def test_allow_no_auth_starts_open_and_warns_loudly(self):
        with self.assertLogs(level='WARNING') as logs:
            server = import_server(self.key_file(), allow_no_auth='1')
        self.assertTrue(any('authentication is OFF' in m for m in logs.output))
        server._check_auth(None)  # open: nothing raises

    def test_allow_no_auth_must_be_exactly_one(self):
        for value in ('0', 'true', 'yes', ''):
            with self.subTest(value=value), self.assertRaises(SystemExit):
                import_server(self.key_file(), allow_no_auth=value)

    def test_real_key_keeps_auth_on_even_with_allow_no_auth(self):
        key = secrets.token_hex(32)
        server = import_server(self.key_file(key + '\n'), allow_no_auth='1')
        with self.assertRaises(_HTTPException):
            server._check_auth(None)

    def test_valid_key_starts_and_authorises(self):
        key = secrets.token_hex(32)
        server = import_server(self.key_file(key + '\n'))
        server._check_auth('Bearer ' + key)  # no exception


class ConstantTimeTests(_TmpDirCase):
    """Fix 2: hmac.compare_digest, against every key, never short-circuiting."""

    def setUp(self):
        super().setUp()
        self.keys = [secrets.token_hex(32) for _ in range(3)]
        self.server = import_server(self.key_file('\n'.join(self.keys) + '\n'))

    def test_every_configured_key_is_accepted_and_others_rejected(self):
        for key in self.keys:
            self.server._check_auth('Bearer ' + key)
        for bad in (None, '', 'Bearer ', 'Bearer nope', self.keys[0], 'bearer ' + self.keys[0],
                    'Bearer ' + self.keys[0] + 'x', 'Bearer é'):
            with self.subTest(bad=len(bad or '')), self.assertRaises(_HTTPException) as ctx:
                self.server._check_auth(bad)
            self.assertEqual(ctx.exception.status_code, 401)

    def test_compare_digest_is_used_for_every_key_even_after_a_match(self):
        import hmac
        real = hmac.compare_digest
        with mock.patch.object(hmac, 'compare_digest', side_effect=real) as spy:
            self.server._check_auth('Bearer ' + self.keys[0])  # first key matches
        self.assertEqual(spy.call_count, len(self.keys))
        for call in spy.call_args_list:
            self.assertTrue(all(isinstance(a, bytes) for a in call.args))

    def test_compare_digest_is_used_when_nothing_matches(self):
        import hmac
        real = hmac.compare_digest
        with mock.patch.object(hmac, 'compare_digest', side_effect=real) as spy:
            with self.assertRaises(_HTTPException):
                self.server._check_auth('Bearer wrong')
        self.assertEqual(spy.call_count, len(self.keys))


def _run_serve(subcmd, workdir, umask='0', extra_env=None):
    """Run serve.sh under the given umask; returns the CompletedProcess."""
    env = dict(os.environ, W=workdir)
    env.update(extra_env or {})
    return subprocess.run(['bash', '-c', f'umask {umask}; exec bash "$0" "$@"', SERVE_SH, subcmd],
                          env=env, capture_output=True, text=True, timeout=60)


class KeyFileCreationTests(_TmpDirCase):
    """Fixes 3 and 4: serve.sh creates the key file 0600 from the first byte, and says so."""

    def setUp(self):
        super().setUp()
        self.w = os.path.join(self.dir, 'work')

    def _recording_chmod_path(self):
        """A PATH whose chmod first records the mode of what it is about to change."""
        bindir = os.path.join(self.dir, 'bin')
        os.mkdir(bindir)
        log = os.path.join(self.dir, 'chmod.log')
        real = subprocess.run(['bash', '-c', 'command -v chmod'], capture_output=True,
                              text=True).stdout.strip()
        shim = os.path.join(bindir, 'chmod')
        with open(shim, 'w') as f:
            f.write('#!/bin/bash\n'
                    'for last; do :; done\n'
                    f'stat -c %a "$last" >> "{log}" 2>/dev/null\n'
                    f'exec "{real}" "$@"\n')
        os.chmod(shim, 0o755)
        return bindir + os.pathsep + os.environ['PATH'], log

    def test_key_file_is_never_more_permissive_than_0600_even_with_umask_0(self):
        path_env, log = self._recording_chmod_path()
        res = _run_serve('ensure-key', self.w, umask='0', extra_env={'PATH': path_env})
        self.assertEqual(res.returncode, 0, res.stderr)
        key_path = os.path.join(self.w, '.api_key')
        self.assertEqual(stat.S_IMODE(os.stat(key_path).st_mode), 0o600)
        # Nothing ever had to chmod a too-open file: every recorded mode is already 600.
        seen = _read(log).split() if os.path.exists(log) else []
        self.assertTrue(all(m == '600' for m in seen), f'chmod saw modes {seen}')

    def test_work_directory_is_created_0700(self):
        res = _run_serve('ensure-key', self.w, umask='0')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(self.w).st_mode), 0o700)

    def test_generated_key_is_announced_with_file_path_and_never_printed(self):
        res = _run_serve('ensure-key', self.w)
        self.assertEqual(res.returncode, 0, res.stderr)
        key_path = os.path.join(self.w, '.api_key')
        key = _read(key_path).strip()
        self.assertEqual(len(key), 64)
        out = res.stdout + res.stderr
        self.assertIn(key_path, out)
        self.assertIn('cat', out)  # tells the operator how to read it
        self.assertFalse(key in out, 'the key value leaked into the announcement')

    def test_existing_key_is_left_alone_and_not_announced(self):
        os.makedirs(self.w, mode=0o700)
        key_path = os.path.join(self.w, '.api_key')
        with open(key_path, 'w') as f:
            f.write('keep-me\n')
        res = _run_serve('ensure-key', self.w)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(_read(key_path), 'keep-me\n')
        self.assertNotIn(key_path, res.stdout + res.stderr)

    def test_failure_to_create_the_key_aborts_instead_of_reporting_success(self):
        blocker = os.path.join(self.dir, 'a-file')
        with open(blocker, 'w'):
            pass
        res = _run_serve('ensure-key', os.path.join(blocker, 'work'))  # parent is a file
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn('已產生', res.stdout)


if __name__ == '__main__':
    unittest.main()
