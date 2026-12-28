# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Security behaviour of the server's key file (issue #17), in server/keyauth.py, which the gateway
imports: fail-closed loading and constant-time key comparison. What the gateway does with it is in
tests/test_gateway_keys.py and tests/test_gateway_core.py.

The first single-file server, which these fixes were made for, is deleted (#467).

No test prints or asserts a key value: keys are random and temporary.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_server_security
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hmac
import importlib.util
import secrets
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_DIR = os.path.join(REPO, 'server')


def _load_keyauth():
    spec = importlib.util.spec_from_file_location('keyauth_under_test', os.path.join(SERVER_DIR, 'keyauth.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


keyauth = _load_keyauth()


class TheFirstServerIsGone(unittest.TestCase):
    def test_its_files_are_deleted_and_the_key_module_stays(self):
        left = [name for name in ('server.py', 'Dockerfile', 'serve.sh')
                if os.path.exists(os.path.join(SERVER_DIR, name))]
        self.assertEqual(left, [])
        self.assertTrue(os.path.isfile(os.path.join(SERVER_DIR, 'keyauth.py')), 'control: the gateway imports it')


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
    """Fix 1: no key (missing or empty file) is an error, unless no authentication is asked for."""

    def test_missing_key_file_is_refused(self):
        with self.assertRaises(keyauth.KeyConfigError) as ctx:
            keyauth.load_keys(self.key_file())
        self.assertIn('ALLOW_NO_AUTH', str(ctx.exception))

    def test_empty_key_file_is_refused(self):
        for content in ('', '\n', '  \n\n'):
            with self.subTest(content=content), self.assertRaises(keyauth.KeyConfigError):
                keyauth.load_keys(self.key_file(content))

    def test_allow_no_auth_gives_no_keys_and_warns_loudly(self):
        with self.assertLogs(level='WARNING') as logs:
            keys = keyauth.load_keys(self.key_file(), allow_no_auth=True)
        self.assertEqual(keys, [])
        self.assertTrue(any('authentication is OFF' in m for m in logs.output))

    def test_a_real_key_is_loaded_even_with_allow_no_auth(self):
        key = secrets.token_hex(32)
        keys = keyauth.load_keys(self.key_file(key + '\n'), allow_no_auth=True)
        self.assertEqual(len(keys), 1)
        self.assertFalse(keyauth.key_matches(None, keys))

    def test_a_valid_key_authorises(self):
        key = secrets.token_hex(32)
        keys = keyauth.load_keys(self.key_file(key + '\n'))
        self.assertTrue(keyauth.key_matches('Bearer ' + key, keys))


class ConstantTimeTests(_TmpDirCase):
    """Fix 2: hmac.compare_digest, against every key, never short-circuiting."""

    def setUp(self):
        super().setUp()
        self.keys = [secrets.token_hex(32) for _ in range(3)]
        self.loaded = keyauth.load_keys(self.key_file('\n'.join(self.keys) + '\n'))

    def test_every_configured_key_is_accepted_and_others_rejected(self):
        for key in self.keys:
            self.assertTrue(keyauth.key_matches('Bearer ' + key, self.loaded))
        for bad in (None, '', 'Bearer ', 'Bearer nope', self.keys[0], 'bearer ' + self.keys[0],
                    'Bearer ' + self.keys[0] + 'x', 'Bearer é'):
            with self.subTest(bad=len(bad or '')):
                self.assertFalse(keyauth.key_matches(bad, self.loaded))

    def test_compare_digest_is_used_for_every_key_even_after_a_match(self):
        real = hmac.compare_digest
        with mock.patch.object(hmac, 'compare_digest', side_effect=real) as spy:
            self.assertTrue(keyauth.key_matches('Bearer ' + self.keys[0], self.loaded))  # first key matches
        self.assertEqual(spy.call_count, len(self.keys))
        for call in spy.call_args_list:
            self.assertTrue(all(isinstance(a, bytes) for a in call.args))

    def test_compare_digest_is_used_when_nothing_matches(self):
        real = hmac.compare_digest
        with mock.patch.object(hmac, 'compare_digest', side_effect=real) as spy:
            self.assertFalse(keyauth.key_matches('Bearer wrong', self.loaded))
        self.assertEqual(spy.call_count, len(self.keys))


if __name__ == '__main__':
    unittest.main()
