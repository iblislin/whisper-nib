# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tls.use_os_trust_store(): verification through the OS when truststore is there, a quiet
fallback when it is not, once per process; and the program turns it on before any HTTPS."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import tls  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class UseOsTrustStore(unittest.TestCase):
    def setUp(self):
        tls._state['active'] = None
        self.addCleanup(tls._state.__setitem__, 'active', None)

    def test_injects_truststore_when_installed(self):
        fake = types.SimpleNamespace(inject_into_ssl=mock.Mock())
        with mock.patch.dict(sys.modules, {'truststore': fake}):
            self.assertIs(tls.use_os_trust_store(), True)
        fake.inject_into_ssl.assert_called_once_with()
        self.assertIs(tls.active(), True)

    def test_falls_back_quietly_without_the_package(self):
        with mock.patch.dict(sys.modules, {'truststore': None}):   # import raises ImportError
            self.assertIs(tls.use_os_trust_store(), False)
        self.assertIs(tls.active(), False)

    def test_an_injection_error_never_stops_the_program(self):
        fake = types.SimpleNamespace(inject_into_ssl=mock.Mock(side_effect=OSError('no verifier')))
        with mock.patch.dict(sys.modules, {'truststore': fake}):
            self.assertIs(tls.use_os_trust_store(), False)

    def test_runs_once(self):
        fake = types.SimpleNamespace(inject_into_ssl=mock.Mock())
        with mock.patch.dict(sys.modules, {'truststore': fake}):
            tls.use_os_trust_store()
            tls.use_os_trust_store()
        fake.inject_into_ssl.assert_called_once_with()

    def test_not_active_before_it_ran(self):
        self.assertIsNone(tls.active())


class WiredBeforeAnyHttps(unittest.TestCase):
    """main.py's entry turns it on before the --selftest / --update-check / app branches."""

    def test_entry_calls_it_before_the_branches(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as f:
            source = f.read()
        entry = source[source.index("if __name__ == '__main__':"):]
        call = entry.index('tls.use_os_trust_store()')
        for branch in ("'--selftest'", "'--update-check'", 'WhisperWriterApp('):
            self.assertLess(call, entry.index(branch), branch)

    def test_the_windows_build_locks_and_bundles_it(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            lock = f.read()
        self.assertIn('truststore==', lock)
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("'truststore'", spec)
        self.assertIn("'whisperwriter.tls'", spec)


if __name__ == '__main__':
    unittest.main()
