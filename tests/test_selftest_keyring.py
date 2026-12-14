# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The frozen app's selftest reports which credential-store backend `keyring` picked and whether a
throwaway entry survives a round trip (#48 P1). keyring finds its backends through entry-point
metadata; when the freezer leaves that metadata out, the app falls back to the `fail` backend
WITHOUT AN ERROR and credentials.py quietly keeps the key in a 0600 file. Only a report that names
the backend catches it (CI compares it with packaging/windows/smoke-expect.json,
tests/test_windows_ci.py::KeyringInTheFrozenApp).

Here the report is built against the in-memory fake backend and the `fail` backend, never the real
credential store of the machine the tests run on. The probe value is random and must not appear in
anything the selftest prints or reports.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_selftest_keyring -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

import keyring
import keyring.backends.fail

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fake_keyring  # noqa: E402
from whisperwriter import selftest  # noqa: E402


class AddKeyring(unittest.TestCase):
    def setUp(self):
        self.fake = fake_keyring.install(self)

    def report(self):
        report, out = {}, io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            selftest.add_keyring(report)
        return report, out.getvalue()

    def test_the_report_names_the_backend_class_and_a_round_trip_that_worked(self):
        report, _ = self.report()
        self.assertEqual(report['keyring_backend'], 'FakeKeyring')
        self.assertIs(report['keyring_roundtrip'], True)

    def test_the_probe_entry_is_gone_afterwards(self):
        self.report()
        self.assertEqual(self.fake.data, {})

    def test_the_probe_uses_its_own_service_not_the_one_of_the_users_keys(self):
        seen = []
        original = self.fake.set_password
        self.fake.set_password = lambda service, user, value: (seen.append((service, user)),
                                                                original(service, user, value))
        self.report()
        self.assertEqual(seen, [('WhisperNib-selftest', 'probe')])

    def test_the_value_is_random_each_time_and_never_printed_or_reported(self):
        values = []
        original = self.fake.set_password
        self.fake.set_password = lambda service, user, value: (values.append(value),
                                                                original(service, user, value))
        first, printed_first = self.report()
        second, printed_second = self.report()
        self.assertEqual(len(values), 2)
        self.assertNotEqual(values[0], values[1])
        self.assertGreaterEqual(len(values[0]), 16)
        for value, printed, report in ((values[0], printed_first, first),
                                       (values[1], printed_second, second)):
            self.assertNotIn(value, printed)
            self.assertNotIn(value, json.dumps(report))

    def test_the_fail_backend_is_named_and_the_round_trip_is_false_not_an_exception(self):
        keyring.set_keyring(keyring.backends.fail.Keyring())
        report, _ = self.report()
        self.assertEqual(report['keyring_backend'], 'Keyring')      # the class is called Keyring
        self.assertIs(report['keyring_roundtrip'], False)

    def test_a_store_that_hands_back_another_value_is_a_failed_round_trip(self):
        self.fake.altered_read = 'something else'
        report, _ = self.report()
        self.assertIs(report['keyring_roundtrip'], False)

    def test_a_store_that_refuses_the_write_is_a_failed_round_trip(self):
        self.fake.fail_set = keyring.errors.PasswordSetError('locked')
        report, _ = self.report()
        self.assertIs(report['keyring_roundtrip'], False)
        self.assertEqual(self.fake.data, {})

    def test_a_store_that_never_answers_does_not_hang_the_selftest(self):
        self.fake.read_delay = 1.0
        with mock.patch.object(selftest, 'KEYRING_PROBE_TIMEOUT_S', 0.1):
            report, _ = self.report()
        self.assertIs(report['keyring_roundtrip'], False)

    def test_the_report_has_only_the_two_keys_and_a_printed_line_says_neither_value(self):
        report, printed = self.report()
        self.assertEqual(sorted(report), ['keyring_backend', 'keyring_roundtrip'])
        self.assertIn('keyring', printed)


if __name__ == '__main__':
    unittest.main()
