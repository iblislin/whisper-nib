# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The credential store (#48): API keys live in the OS credential store (Windows Credential Manager,
Linux Secret Service) through `keyring`, one entry per server origin, with a 0600 file as the
fallback where no store is available.

Every test runs against an in-memory fake keyring backend (`FakeKeyring`) or the `fail` backend;
nothing here touches the real credential store of the machine the tests run on. A key in a test
is a sentinel string, and the module must never log or print one.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_credentials -v
"""
import contextlib
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import keyring
import keyring.backend
import keyring.backends.fail
import keyring.errors

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import credentials  # noqa: E402

SERVER = 'https://whisper.example.com/v1'
OTHER_SERVER = 'http://127.0.0.1:8000/v1'
SENTINEL = 'sk-SENTINEL-do-not-log-0123456789'
SENTINEL_2 = 'sk-SENTINEL-second-9876543210'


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


class CredentialsCase(unittest.TestCase):
    """A fresh fake store, a throwaway data folder and an empty cache for every test."""

    def setUp(self):
        self._saved = keyring.get_keyring()
        self.addCleanup(keyring.set_keyring, self._saved)
        self.fake = FakeKeyring()
        keyring.set_keyring(self.fake)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, 'credentials.json')
        patch = mock.patch.object(credentials, 'file_path', lambda: self.file)
        patch.start()
        self.addCleanup(patch.stop)
        credentials.reset()
        self.addCleanup(credentials.reset)

    def use_no_keyring(self):
        keyring.set_keyring(keyring.backends.fail.Keyring())
        credentials.reset()

    def file_entries(self):
        with open(self.file, encoding='utf-8') as handle:
            return json.load(handle)['entries']


class OriginTest(unittest.TestCase):
    def test_origin_drops_scheme_case_default_port_and_path(self):
        self.assertEqual(credentials.origin('HTTPS://Whisper.Example.com:443/v1/'),
                         'https://whisper.example.com')

    def test_origin_keeps_a_non_default_port(self):
        self.assertEqual(credentials.origin('http://127.0.0.1:8000/v1'),
                         'http://127.0.0.1:8000')

    def test_origin_drops_the_default_http_port(self):
        self.assertEqual(credentials.origin('http://Example.com:80/'), 'http://example.com')


class RoundTripTest(CredentialsCase):
    def test_store_get_delete_round_trip(self):
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        credentials.delete(SERVER)
        self.assertIsNone(credentials.get(SERVER))

    def test_the_entry_is_keyed_by_service_and_origin(self):
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(list(self.fake.data),
                         [('WhisperNib', 'api:https://whisper.example.com')])

    def test_two_origins_are_kept_apart(self):
        credentials.store(SERVER, SENTINEL)
        credentials.store(OTHER_SERVER, SENTINEL_2)
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertEqual(credentials.get(OTHER_SERVER), SENTINEL_2)
        credentials.delete(SERVER)
        self.assertEqual(credentials.get(OTHER_SERVER), SENTINEL_2)

    def test_the_same_origin_through_another_path_is_the_same_entry(self):
        credentials.store('https://whisper.example.com/v1', SENTINEL)
        self.assertEqual(credentials.get('HTTPS://WHISPER.example.com:443/other'), SENTINEL)

    def test_deleting_an_entry_that_is_not_there_is_not_an_error(self):
        credentials.delete(SERVER)

    def test_store_reports_the_backend_it_used(self):
        used = credentials.store(SERVER, SENTINEL)
        self.assertEqual(used.name, 'other')
        self.assertIsNone(used.path)


class FileFallbackTest(CredentialsCase):
    def test_no_keyring_stores_in_a_file_that_is_0600_from_the_first_byte(self):
        if os.name == 'nt':
            self.skipTest('POSIX file modes do not exist on Windows (the profile folder is private)')
        self.use_no_keyring()
        modes = []
        real_open = os.open

        def spy(path, flags, mode=0o777, *args, **kwargs):
            if str(path).startswith(self.tmp.name):
                modes.append((flags & os.O_EXCL, mode))
            return real_open(path, flags, mode, *args, **kwargs)

        with mock.patch('os.open', spy):
            used = credentials.store(SERVER, SENTINEL)
        self.assertEqual(used.name, 'file')
        self.assertEqual(used.path, self.file)
        self.assertEqual(stat.S_IMODE(os.stat(self.file).st_mode), 0o600)
        self.assertEqual(modes, [(os.O_EXCL, 0o600)])
        self.assertEqual(self.file_entries(), {'api:https://whisper.example.com': SENTINEL})
        self.assertEqual(credentials.get(SERVER), SENTINEL)

    def test_the_file_is_replaced_not_rewritten_in_place(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        first = os.stat(self.file).st_ino
        credentials.store(OTHER_SERVER, SENTINEL_2)
        self.assertNotEqual(os.stat(self.file).st_ino, first)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ['credentials.json'])

    def test_backend_names_the_file_when_there_is_no_keyring(self):
        self.use_no_keyring()
        self.assertEqual(credentials.backend().name, 'file')
        self.assertEqual(credentials.backend().path, self.file)

    def test_a_store_that_raises_falls_back_to_the_file(self):
        self.fake.fail_set = keyring.errors.KeyringLocked('locked')
        used = credentials.store(SERVER, SENTINEL)
        self.assertEqual(used.name, 'file')
        self.assertEqual(self.file_entries(), {'api:https://whisper.example.com': SENTINEL})

    def test_a_backend_that_blocks_falls_back_to_the_file_within_the_timeout(self):
        self.fake.read_delay = 3.0
        with mock.patch.object(credentials, 'KEYRING_TIMEOUT_S', 0.2):
            started = time.monotonic()
            used = credentials.store(SERVER, SENTINEL)
            elapsed = time.monotonic() - started
        self.assertEqual(used.name, 'file')
        self.assertLess(elapsed, 1.5)
        self.assertEqual(self.file_entries(), {'api:https://whisper.example.com': SENTINEL})

    def test_a_blocked_backend_is_not_waited_for_on_every_call(self):
        self.fake.read_delay = 3.0
        with mock.patch.object(credentials, 'KEYRING_TIMEOUT_S', 0.2):
            credentials.store(SERVER, SENTINEL)
            credentials.reset_cache()
            started = time.monotonic()
            self.assertEqual(credentials.get(SERVER), SENTINEL)
            self.assertLess(time.monotonic() - started, 0.15)

    def test_a_get_that_blocks_returns_no_key_in_time_and_is_not_retried_at_once(self):
        self.fake.data[('WhisperNib', 'api:https://whisper.example.com')] = SENTINEL
        self.fake.read_delay = 3.0
        with mock.patch.object(credentials, 'KEYRING_TIMEOUT_S', 0.2):
            started = time.monotonic()
            self.assertIsNone(credentials.get(SERVER))
            self.assertLess(time.monotonic() - started, 1.5)
            started = time.monotonic()
            self.assertIsNone(credentials.get(SERVER))
            self.assertLess(time.monotonic() - started, 0.15)

    def test_the_file_entry_wins_over_an_older_one_in_the_store(self):
        self.fake.data[('WhisperNib', 'api:https://whisper.example.com')] = SENTINEL
        self.fake.fail_set = keyring.errors.KeyringLocked('locked')
        credentials.store(SERVER, SENTINEL_2)
        credentials.reset_cache()
        self.assertEqual(credentials.get(SERVER), SENTINEL_2)

    def test_delete_removes_the_file_entry_and_an_emptied_file(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        credentials.delete(SERVER)
        self.assertIsNone(credentials.get(SERVER))
        self.assertFalse(os.path.exists(self.file))

    def test_delete_keeps_the_other_file_entries(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        credentials.store(OTHER_SERVER, SENTINEL_2)
        credentials.delete(SERVER)
        self.assertEqual(self.file_entries(), {'api:http://127.0.0.1:8000': SENTINEL_2})

    def test_a_corrupt_file_reads_as_no_key_and_is_not_overwritten_blindly(self):
        self.use_no_keyring()
        with open(self.file, 'w', encoding='utf-8') as handle:
            handle.write('{not json')
        self.assertIsNone(credentials.get(SERVER))
        with self.assertRaises(credentials.CredentialWriteError):
            credentials.store(SERVER, SENTINEL)
        with open(self.file, encoding='utf-8') as handle:
            self.assertEqual(handle.read(), '{not json')


class ReadBackTest(CredentialsCase):
    def test_a_read_back_that_differs_raises_and_reports_nothing_stored(self):
        self.fake.altered_read = SENTINEL_2
        with self.assertRaises(credentials.CredentialWriteError):
            credentials.store(SERVER, SENTINEL)

    def test_a_failed_store_is_not_cached_as_the_key(self):
        self.fake.altered_read = SENTINEL_2
        with self.assertRaises(credentials.CredentialWriteError):
            credentials.store(SERVER, SENTINEL)
        self.fake.altered_read = None
        self.fake.data.clear()
        self.assertIsNone(credentials.get(SERVER))

    def test_the_comparison_is_by_sha256_digest(self):
        calls = []
        real = hashlib.sha256

        def spy(data=b'', **kwargs):
            calls.append(data)
            return real(data, **kwargs)

        with mock.patch.object(credentials.hashlib, 'sha256', spy):
            credentials.store(SERVER, SENTINEL)
        self.assertEqual(calls.count(SENTINEL.encode()), 2)

    def test_an_error_text_never_carries_the_key(self):
        self.fake.altered_read = SENTINEL_2
        with self.assertRaises(credentials.CredentialWriteError) as caught:
            credentials.store(SERVER, SENTINEL)
        self.assertNotIn(SENTINEL, str(caught.exception))
        self.assertNotIn(SENTINEL_2, str(caught.exception))


class CacheTest(CredentialsCase):
    """The key is read on the dictation path, so a second read must not reach the store."""

    def test_a_second_get_does_not_reach_the_backend(self):
        credentials.store(SERVER, SENTINEL)
        credentials.reset_cache()
        credentials.get(SERVER)
        reads = self.fake.reads
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertEqual(self.fake.reads, reads)

    def test_a_missing_key_is_cached_too(self):
        self.assertIsNone(credentials.get(SERVER))
        reads = self.fake.reads
        self.assertIsNone(credentials.get(SERVER))
        self.assertEqual(self.fake.reads, reads)

    def test_store_and_delete_refresh_the_cache(self):
        credentials.get(SERVER)
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        credentials.delete(SERVER)
        self.assertIsNone(credentials.get(SERVER))

    def test_prefetch_warms_the_cache_on_a_thread(self):
        credentials.store(SERVER, SENTINEL)
        credentials.reset_cache()
        thread = credentials.prefetch(SERVER)
        thread.join(5)
        reads = self.fake.reads
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertEqual(self.fake.reads, reads)


class EffectiveKeyTest(CredentialsCase):
    def test_a_real_environment_variable_wins_and_is_reported_as_env(self):
        credentials.store(SERVER, SENTINEL)
        key, source = credentials.effective_key(SERVER, {'OPENAI_API_KEY': SENTINEL_2})
        self.assertEqual((key, source), (SENTINEL_2, 'env'))

    def test_an_empty_environment_variable_does_not_win(self):
        credentials.store(SERVER, SENTINEL)
        key, source = credentials.effective_key(SERVER, {'OPENAI_API_KEY': ''})
        self.assertEqual((key, source), (SENTINEL, 'other'))

    def test_the_store_is_used_when_there_is_no_variable(self):
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(credentials.effective_key(SERVER, {}), (SENTINEL, 'other'))

    def test_no_key_anywhere(self):
        self.assertEqual(credentials.effective_key(SERVER, {}), (None, None))

    def test_a_key_in_the_file_is_reported_as_file(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(credentials.effective_key(SERVER, {}), (SENTINEL, 'file'))

    def test_environ_defaults_to_the_real_environment(self):
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': SENTINEL_2}):
            self.assertEqual(credentials.effective_key(SERVER), (SENTINEL_2, 'env'))


class AdoptFileEntriesTest(CredentialsCase):
    def test_entries_move_to_the_system_store_and_the_file_is_deleted(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        credentials.store(OTHER_SERVER, SENTINEL_2)
        keyring.set_keyring(self.fake)
        credentials.reset()
        moved = credentials.adopt_file_entries()
        self.assertEqual(moved, 2)
        self.assertFalse(os.path.exists(self.file))
        self.assertEqual(self.fake.data[('WhisperNib', 'api:https://whisper.example.com')], SENTINEL)
        self.assertEqual(self.fake.data[('WhisperNib', 'api:http://127.0.0.1:8000')], SENTINEL_2)

    def test_nothing_moves_while_there_is_still_no_system_store(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(credentials.adopt_file_entries(), 0)
        self.assertEqual(self.file_entries(), {'api:https://whisper.example.com': SENTINEL})

    def test_an_entry_that_does_not_read_back_stays_in_the_file(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        keyring.set_keyring(self.fake)
        credentials.reset()
        self.fake.altered_read = SENTINEL_2
        self.assertEqual(credentials.adopt_file_entries(), 0)
        self.assertEqual(self.file_entries(), {'api:https://whisper.example.com': SENTINEL})

    def test_without_a_file_there_is_nothing_to_do(self):
        self.assertEqual(credentials.adopt_file_entries(), 0)
        self.assertEqual(self.fake.reads, 0)


class NeverLogsTest(CredentialsCase):
    def run_everything(self):
        credentials.store(SERVER, SENTINEL)
        credentials.get(SERVER)
        credentials.effective_key(SERVER, {'OPENAI_API_KEY': SENTINEL_2})
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        with contextlib.suppress(Exception):
            self.fake.altered_read = SENTINEL_2
            keyring.set_keyring(self.fake)
            credentials.reset()
            credentials.store(OTHER_SERVER, SENTINEL)
        self.fake.altered_read = None
        credentials.adopt_file_entries()
        credentials.delete(SERVER)

    def test_no_log_line_carries_a_key(self):
        with self.assertLogs('whisperwriter.credentials', level='DEBUG') as logs:
            credentials._log.debug('probe')
            self.run_everything()
        text = '\n'.join(logs.output)
        for secret in (SENTINEL, SENTINEL_2):
            self.assertNotIn(secret, text)

    def test_nothing_is_printed(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.run_everything()
        for secret in (SENTINEL, SENTINEL_2):
            self.assertNotIn(secret, out.getvalue() + err.getvalue())


class ThreadSafetyTest(CredentialsCase):
    def test_concurrent_stores_to_the_file_do_not_lose_entries(self):
        self.use_no_keyring()
        servers = [f'https://s{n}.example.com/v1' for n in range(8)]
        threads = [threading.Thread(target=credentials.store, args=(s, f'{SENTINEL}-{n}'))
                   for n, s in enumerate(servers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(self.file_entries()), 8)


if __name__ == '__main__':
    unittest.main()
