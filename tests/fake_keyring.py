# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An in-memory `keyring` backend for tests (#48), shared by tests/test_credentials.py and the
sign-in tests. Nothing that uses it can reach the real credential store of the machine the tests
run on; `install()` also points credentials.py's file fallback and cache at a throwaway folder.
"""
import os
import tempfile
import time
from unittest import mock

import keyring
import keyring.backend
import keyring.errors


class FakeKeyring(keyring.backend.KeyringBackend):
    """An in-memory credential store, with hooks for the failures a real one has."""
    priority = 5

    def __init__(self):
        super().__init__()
        self.data = {}
        self.reads = 0
        self.fail_set = None
        self.altered_read = None
        self.read_delay = 0.0

    def get_password(self, service, username):
        self.reads += 1
        if self.read_delay:
            time.sleep(self.read_delay)
        if self.altered_read is not None:
            return self.altered_read
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        if self.fail_set is not None:
            raise self.fail_set
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self.data:
            raise keyring.errors.PasswordDeleteError('no such entry')
        del self.data[(service, username)]


def install(case):
    """Make `case` (a unittest.TestCase) use a fresh FakeKeyring, a throwaway data folder for
    credentials.json and an empty credential cache; everything is undone by its cleanups.
    Returns the FakeKeyring. Sets case.tmp (the folder) and case.file (credentials.json)."""
    from whisperwriter import credentials
    saved = keyring.get_keyring()
    case.addCleanup(keyring.set_keyring, saved)
    fake = FakeKeyring()
    keyring.set_keyring(fake)
    case.tmp = tempfile.TemporaryDirectory()
    case.addCleanup(case.tmp.cleanup)
    case.file = os.path.join(case.tmp.name, 'credentials.json')
    patch = mock.patch.object(credentials, 'file_path', lambda: case.file)
    patch.start()
    case.addCleanup(patch.stop)
    credentials.reset()
    case.addCleanup(credentials.reset)
    return fake
