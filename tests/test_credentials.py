# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The credential store (#48): API keys live in the OS credential store (Windows Credential Manager,
Linux Secret Service) through `keyring`, one entry per server origin, with a 0600 file as the
fallback where no store is available.

Every test runs against an in-memory fake keyring backend (`FakeKeyring`) or the `fail` backend;
nothing here touches the real credential store of the machine the tests run on. A key in a test
is a sentinel string, and the module must never log or print one.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_credentials -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import json
import os
import stat
import sys
import threading
import time
import unittest
from unittest import mock

import keyring
import keyring.backends.fail
import keyring.errors

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fake_keyring  # noqa: E402
from whisperwriter import credentials  # noqa: E402

SERVER = 'https://whisper.example.com/v1'
OPENAI = 'https://api.openai.com/v1'
OTHER_SERVER = 'http://127.0.0.1:8000/v1'
SENTINEL = 'sk-SENTINEL-do-not-log-0123456789'
SENTINEL_2 = 'sk-SENTINEL-second-9876543210'


class CredentialsCase(unittest.TestCase):
    """A fresh fake store, a throwaway data folder and an empty cache for every test."""

    def setUp(self):
        self.fake = fake_keyring.install(self)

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


class KeyThatCannotBeSentTest(CredentialsCase):
    """#383: the HTTP library refuses such a header and writes it, with the key, into its exception and
    its log. So no key leaves this module that a header cannot hold; what stands around one goes."""

    AROUND = (SENTINEL + '\n', SENTINEL + '\r\n', f'  {SENTINEL} ', '\t' + SENTINEL)
    INSIDE = (SENTINEL + '\nx', SENTINEL + ' x', SENTINEL + '字', SENTINEL + '\x00', SENTINEL + '\u200b')

    def test_what_stands_around_a_key_is_not_stored(self):
        for key in self.AROUND:
            credentials.store(SERVER, key)
            self.assertEqual(list(self.fake.data.values()), [SENTINEL])
            self.assertEqual(credentials.get(SERVER), SENTINEL)

    def test_one_that_no_header_holds_is_refused_and_the_old_one_stays(self):
        credentials.store(SERVER, SENTINEL_2)
        for key in (*self.INSIDE, '', ' \n'):
            with self.assertRaises(credentials.CredentialWriteError) as caught:
                credentials.store(SERVER, key)
            self.assertFalse(SENTINEL in str(caught.exception), 'the key is in the message')
            self.assertEqual(credentials.get(SERVER), SENTINEL_2)

    def test_one_that_an_earlier_version_stored(self):
        entry = ('WhisperNib', 'api:https://whisper.example.com')
        for keys, want in ((self.AROUND, SENTINEL), (self.INSIDE, None)):
            for key in keys:
                self.fake.data[entry] = key
                credentials.reset_cache()
                self.assertEqual(credentials.get(SERVER), want, 'the store')
                self.assertEqual(credentials.effective_key(SERVER, {})[0], want)
        self.use_no_keyring()
        for keys, want in ((self.AROUND, SENTINEL), (self.INSIDE, None)):
            for key in keys:
                with open(self.file, 'w', encoding='utf-8') as handle:
                    json.dump({'entries': {entry[1]: key}}, handle)
                credentials.reset_cache()
                self.assertEqual(credentials.get(SERVER), want, 'the file')

    def test_one_of_the_environment(self):
        for keys, want in ((self.AROUND, (SENTINEL, 'env')), (self.INSIDE, (None, None))):
            for key in keys:
                self.assertEqual(credentials.effective_key(OPENAI, {'OPENAI_API_KEY': key}), want)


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

    def test_a_full_disk_leaves_the_old_key_and_no_file_with_the_new_one(self):
        """#378: the new key would stay readable in a temporary file that nobody looks for."""
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        folder, new, seen = os.path.dirname(self.file), 'sk-the-new-key', []

        def full(_number):
            seen.extend(name for name in os.listdir(folder) if name.endswith('.tmp'))
            raise OSError(28, 'No space left on device')
        with mock.patch.object(credentials.os, 'fsync', full), \
                self.assertRaises(credentials.CredentialWriteError):
            credentials.store(SERVER, new)
        self.assertEqual(len(seen), 1, 'control: it was being written')
        self.assertEqual([name for name in os.listdir(folder) if name.endswith('.tmp')], [])
        self.assertEqual(list(self.file_entries().values()), [SENTINEL])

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
            reads = self.fake.reads
            started = time.monotonic()
            self.assertEqual(credentials.get(SERVER), SENTINEL)
            # Not waited for: the blocked store is not asked at all. (That was a bound of 0.15 s
            # on the time, which a stall of the process breaks; a call that waited would have
            # spent the whole 0.2 s timeout, and now shows as a read of the store.)
            self.assertEqual(self.fake.reads, reads, 'the blocked store was asked again')
            self.assertLess(time.monotonic() - started, 1.5)

    def test_a_get_that_blocks_returns_no_key_in_time_and_is_not_retried_at_once(self):
        self.fake.data[('WhisperNib', 'api:https://whisper.example.com')] = SENTINEL
        self.fake.read_delay = 3.0
        with mock.patch.object(credentials, 'KEYRING_TIMEOUT_S', 0.2):
            started = time.monotonic()
            self.assertIsNone(credentials.get(SERVER))
            self.assertLess(time.monotonic() - started, 1.5)
            reads = self.fake.reads
            started = time.monotonic()
            self.assertIsNone(credentials.get(SERVER))
            self.assertEqual(self.fake.reads, reads, 'the blocked store was asked again')
            self.assertLess(time.monotonic() - started, 1.5)

    def test_a_key_behind_a_slow_store_is_found_once_the_store_answers(self):
        # #355: asked again while the slow store is left alone, the program remembered "no key"
        self.fake.data[('WhisperNib', 'api:https://whisper.example.com')] = SENTINEL
        self.fake.read_delay = 3.0
        with mock.patch.object(credentials, 'KEYRING_TIMEOUT_S', 0.2):
            self.assertIsNone(credentials.get(SERVER))      # the read timed out
            self.assertIsNone(credentials.get(SERVER))      # the store is left alone
        self.fake.read_delay = 0
        with mock.patch.object(credentials, '_blocked_until', 0.0):     # BLOCKED_RETRY_S later
            self.assertEqual(credentials.get(SERVER), SENTINEL)

    def test_a_removal_while_the_store_is_left_alone_says_so_and_removes_nothing(self):
        # #355: it said "done", and the key stayed in the store
        credentials.store(SERVER, SENTINEL)
        with mock.patch.object(credentials, '_blocked_until', time.monotonic() + 600):
            with self.assertRaises(credentials.CredentialError):
                credentials.delete(SERVER)
            self.assertEqual(credentials.peek(SERVER)[0], SENTINEL, 'still known as saved')
        credentials.delete(SERVER)                      # the store answers again
        self.assertEqual(self.fake.data, {})
        self.assertIsNone(credentials.get(SERVER))

    def test_a_removal_that_the_store_refuses_leaves_the_key_known(self):
        credentials.store(SERVER, SENTINEL)
        with mock.patch.object(self.fake, 'delete_password',
                               side_effect=keyring.errors.KeyringLocked('locked')):
            with self.assertRaises(credentials.CredentialError):
                credentials.delete(SERVER)
        self.assertEqual(credentials.peek(SERVER)[0], SENTINEL)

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

    def test_a_removal_with_a_file_that_cannot_be_read_says_so_and_removes_nothing(self):
        # #389: it said "done", and the key was still in the file
        self.fake.fail_set = keyring.errors.KeyringLocked('locked')
        credentials.store(SERVER, SENTINEL)
        self.fake.fail_set = None
        self.fake.data[('WhisperNib', 'api:https://whisper.example.com')] = SENTINEL_2
        credentials.reset()
        real = open

        def held(path, *args, **kwargs):
            if path == self.file:
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        with mock.patch.object(credentials, 'open', held, create=True), \
                self.assertRaises(credentials.CredentialError):
            credentials.delete(SERVER)
        self.assertEqual(list(self.fake.data.values()), [SENTINEL_2])
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        credentials.delete(SERVER)                      # the file can be read again
        self.assertEqual((self.fake.data, os.path.exists(self.file)), ({}, False))

    def test_a_removal_with_a_file_that_cannot_be_written_says_so(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        with mock.patch.object(credentials.os, 'remove', side_effect=PermissionError(13, 'in use')), \
                self.assertRaises(credentials.CredentialError):
            credentials.delete(SERVER)
        self.assertEqual(credentials.get(SERVER), SENTINEL)

    def change_while_the_file_is_held(self, key=SENTINEL_2):
        """An entry in the file, the store working again, and a change while the file cannot be read."""
        self.fake.fail_set = keyring.errors.KeyringLocked('locked')
        credentials.store(SERVER, SENTINEL)
        self.fake.fail_set = None
        credentials.reset()
        self.assertEqual(credentials.get(SERVER), SENTINEL, 'control')
        real = open

        def held(path, *args, **kwargs):
            if path == self.file:
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        with mock.patch.object(credentials, 'open', held, create=True):
            credentials.store(SERVER, key)

    def test_a_change_with_a_file_that_cannot_be_read_says_so_and_keeps_the_old_key(self):
        # #393: it said "stored", and after the next start the old entry of the file was used again
        with self.assertRaises(credentials.CredentialWriteError) as caught:
            self.change_while_the_file_is_held()
        self.assertEqual(str(caught.exception), 'the credentials file exists but cannot be read')
        self.assertEqual(self.fake.data, {})            # the store is set back
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        credentials.reset()                             # a restart: the file can be read
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        credentials.store(SERVER, SENTINEL_2)
        credentials.reset()
        self.assertEqual(credentials.get(SERVER), SENTINEL_2)

    def test_a_change_with_a_broken_file_goes_to_the_store(self):
        with open(self.file, 'w', encoding='utf-8') as handle:
            handle.write('{not json')
        self.assertEqual(credentials.store(SERVER, SENTINEL).name, 'other')
        credentials.reset()
        self.assertEqual(credentials.get(SERVER), SENTINEL)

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

    def garble_the_read_after_the_next_write(self):
        """The store takes the next value but cannot give it back; what follows works again."""
        real_set, real_get = self.fake.set_password, self.fake.get_password

        def set_password(service, username, password):
            real_set(service, username, password)
            self.fake.set_password = real_set
            self.fake.get_password = get_password

        def get_password(service, username):
            self.fake.get_password = real_get
            return 'garbled'

        self.fake.set_password = set_password

    def test_a_new_key_that_cannot_be_read_back_leaves_the_old_one(self):
        # #355: a second sign-in; the old key had been written over before the comparison
        credentials.store(SERVER, SENTINEL)
        self.garble_the_read_after_the_next_write()
        with self.assertRaises(credentials.CredentialWriteError):
            credentials.store(SERVER, SENTINEL_2)
        credentials.reset_cache()                       # as after a restart
        self.assertEqual(credentials.get(SERVER), SENTINEL)

    def test_a_first_key_that_cannot_be_read_back_is_not_left_in_the_store(self):
        self.garble_the_read_after_the_next_write()
        with self.assertRaises(credentials.CredentialWriteError):
            credentials.store(SERVER, SENTINEL)
        self.assertEqual(self.fake.data, {})

    def nothing_new(self, old=SENTINEL):
        """A new key is refused; what a restarted program finds is the old one."""
        with self.assertRaises(credentials.CredentialWriteError) as caught:
            credentials.store(SERVER, SENTINEL_2)
        self.assertNotIn(SENTINEL, str(caught.exception))
        self.assertNotIn(SENTINEL_2, str(caught.exception))
        credentials.reset()
        self.assertEqual(credentials.get(SERVER), old)

    def test_the_old_key_stays_when_the_store_fails_after_the_write_and_the_file_too(self):
        # #389: the store had the new key by then, and nobody had the old one
        credentials.store(SERVER, SENTINEL)
        real_set, real_get = self.fake.set_password, self.fake.get_password

        def set_password(service, username, password):
            real_set(service, username, password)
            self.fake.set_password, self.fake.get_password = real_set, get_password

        def get_password(service, username):
            self.fake.get_password = real_get
            raise keyring.errors.KeyringLocked('locked')
        self.fake.set_password = set_password
        with mock.patch.object(credentials, 'write_private_json', side_effect=PermissionError(13, 'in use')):
            self.nothing_new()

    def test_the_old_key_stays_when_its_file_entry_cannot_be_removed(self):
        # #389: the entry of the file wins over the store's, so the new key was "stored" and not used
        self.fake.fail_set = keyring.errors.KeyringLocked('locked')
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(self.file_entries_of(SERVER), SENTINEL, 'control')
        self.fake.fail_set = None
        credentials.reset()
        with mock.patch.object(credentials.os, 'remove', side_effect=PermissionError(13, 'in use')):
            self.nothing_new()
        self.assertEqual(self.fake.data, {})

    def test_a_store_that_was_given_up_does_not_take_the_new_key_later(self):
        # its thread goes on after the timeout, and would write when the failure has been told
        credentials.store(SERVER, SENTINEL)
        others = threading.enumerate()          # of a test before, with a slow store
        go_on, real = threading.Event(), self.fake.get_password
        self.addCleanup(go_on.set)

        def get_password(service, username):
            go_on.wait(20)
            return real(service, username)
        self.fake.get_password = get_password
        with mock.patch.object(credentials, 'KEYRING_TIMEOUT_S', 0.1), \
                mock.patch.object(credentials, 'write_private_json', side_effect=PermissionError(13, 'in use')), \
                self.assertRaises(credentials.CredentialWriteError):
            credentials.store(SERVER, SENTINEL_2)
        late = [thread for thread in threading.enumerate()
                if thread.name == 'credential-store' and thread not in others]
        self.assertEqual(len(late), 1, 'control')
        go_on.set()
        late[0].join(20)
        self.assertEqual(list(self.fake.data.values()), [SENTINEL])

    def file_entries_of(self, base_url):
        with open(self.file, encoding='utf-8') as handle:
            return json.load(handle)['entries'].get('api:' + credentials.origin(base_url))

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


class SlowReadTest(CredentialsCase):
    """#136: a key stored or removed while a slow store is being read. The read's answer is old
    by then and must not end up in the cache."""

    def held_prefetch(self):
        """A prefetch whose read has its answer and is held before it returns; gives the
        function that lets it go and waits for the thread."""
        read = self.fake.get_password
        has_read, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)

        def held(service, username):
            self.fake.get_password = read           # the first read only
            value = read(service, username)
            has_read.set()
            go_on.wait(20)
            return value
        self.fake.get_password = held
        # the read runs on the program's own helper thread, with a time limit of its own
        patch = mock.patch.object(credentials, '_call', lambda function, *args: function(*args))
        patch.start()
        self.addCleanup(patch.stop)
        thread = credentials.prefetch(SERVER)
        self.assertTrue(has_read.wait(20))

        def release():
            go_on.set()
            thread.join(20)
            self.assertFalse(thread.is_alive())
        return release

    def test_a_key_stored_meanwhile_stays(self):
        release = self.held_prefetch()              # it found no key
        credentials.store(SERVER, SENTINEL)
        release()
        self.assertEqual(credentials.get(SERVER), SENTINEL)

    def test_a_key_replaced_meanwhile_is_the_new_one(self):
        credentials.store(SERVER, SENTINEL)
        credentials.reset_cache()
        release = self.held_prefetch()              # it found the old key
        credentials.store(SERVER, SENTINEL_2)
        release()
        self.assertEqual(credentials.get(SERVER), SENTINEL_2)

    def test_a_key_removed_meanwhile_does_not_come_back(self):
        credentials.store(SERVER, SENTINEL)
        credentials.reset_cache()
        release = self.held_prefetch()
        credentials.delete(SERVER)
        release()
        self.assertIsNone(credentials.get(SERVER))

    def test_a_read_that_began_during_the_removal_does_not_bring_it_back(self):
        credentials.store(SERVER, SENTINEL)
        remove, releases = self.fake.delete_password, []

        def slow_remove(service, username):
            releases.append(self.held_prefetch())   # the store still has the key
            remove(service, username)
        self.fake.delete_password = slow_remove
        credentials.delete(SERVER)
        releases[0]()
        self.assertIsNone(credentials.get(SERVER))

    def test_a_removal_of_another_servers_key_costs_one_more_read_and_nothing_else(self):
        credentials.store(SERVER, SENTINEL)
        credentials.reset_cache()
        release = self.held_prefetch()
        credentials.delete(OTHER_SERVER)
        release()
        self.assertEqual(credentials.peek(SERVER)[0], SENTINEL)


class EffectiveKeyTest(CredentialsCase):
    def test_a_real_environment_variable_wins_for_openai_and_is_reported_as_env(self):
        credentials.store(OPENAI, SENTINEL)
        for base_url in (OPENAI, 'https://api.openai.com/v1/', 'HTTPS://API.OPENAI.COM/v1', '', None):
            key, source = credentials.effective_key(base_url, {'OPENAI_API_KEY': SENTINEL_2})
            self.assertEqual((key, source), (SENTINEL_2, 'env'), base_url)

    def test_the_environment_variable_is_never_the_key_of_another_server(self):
        # #132: a key exported for OpenAI is not sent to a server of one's own
        env = {'OPENAI_API_KEY': SENTINEL_2}
        self.assertEqual(credentials.effective_key(SERVER, env), (None, None))
        credentials.store(SERVER, SENTINEL)
        self.assertEqual(credentials.effective_key(SERVER, env), (SENTINEL, 'other'))

    def test_a_look_alike_of_openai_is_another_server(self):
        env = {'OPENAI_API_KEY': SENTINEL_2}
        for base_url in ('https://api.openai.com.evil.example/v1', 'https://api.openai.com@other/v1',
                         'https://evil.example/api.openai.com/v1', 'http://api.openai.com/v1',
                         'https://api.openai.com:8443/v1', 'https://api.openai.com\\@other/v1',
                         'https://notapi.openai.com/v1', 'https://api.openai.com./v1'):
            self.assertEqual(credentials.effective_key(base_url, env), (None, None), base_url)
            self.assertFalse(credentials.env_key_applies(base_url, env), base_url)
            self.assertTrue(credentials.env_key_withheld(base_url, env), base_url)

    def test_what_the_pages_ask_agrees_with_what_is_sent(self):
        for base_url in (OPENAI, '', None, SERVER):
            for env in ({}, {'OPENAI_API_KEY': ''}, {'OPENAI_API_KEY': SENTINEL_2}):
                with self.subTest(base_url=base_url, env=env):
                    sent = credentials.effective_key(base_url, env)[1] == 'env'
                    self.assertEqual(credentials.env_key_applies(base_url, env), sent)
                    if not env.get('OPENAI_API_KEY'):
                        self.assertFalse(credentials.env_key_withheld(base_url, env))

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
            self.assertEqual(credentials.effective_key(OPENAI), (SENTINEL_2, 'env'))
            self.assertEqual(credentials.effective_key(SERVER), (None, None))     # #132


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


class MigrateDotenvTest(CredentialsCase):
    """#48: the plaintext key of `.env` moves to the store at the first start (credentials.
    migrate_dotenv), and its line is removed only after it read back the same."""

    def dotenv(self, name='a.env', text=None):
        path = os.path.join(self.tmp.name, name)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(f'OPENAI_API_KEY={SENTINEL}\n' if text is None else text)
        return path

    def text(self, path):
        with open(path, encoding='utf-8') as handle:
            return handle.read()

    def test_the_key_of_the_first_env_file_that_has_one_is_stored_under_the_origin(self):
        empty = self.dotenv('empty.env', 'OTHER=1\n')
        first = self.dotenv('first.env')
        second = self.dotenv('second.env', f'OPENAI_API_KEY={SENTINEL_2}\n')
        result = credentials.migrate_dotenv([empty, first, second], SERVER)
        self.assertEqual(result.moved.name, 'other')
        self.assertIsNone(result.reason)
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertNotIn('OPENAI_API_KEY', self.text(first) if os.path.exists(first) else '')
        self.assertIn(SENTINEL_2, self.text(second))      # a file that was not the source is left alone

    def test_other_lines_stay_and_a_file_left_empty_is_deleted(self):
        keep = self.dotenv('keep.env', f'HF_HOME=/somewhere\nOPENAI_API_KEY={SENTINEL}\n# note\n')
        alone = self.dotenv('alone.env')
        credentials.migrate_dotenv([keep], SERVER)
        text = self.text(keep)
        self.assertIn('HF_HOME', text)
        self.assertIn('# note', text)
        self.assertNotIn('OPENAI_API_KEY', text)
        credentials.migrate_dotenv([alone], SERVER)
        self.assertFalse(os.path.exists(alone))

    def test_an_emptied_file_is_closed_before_it_is_removed(self):
        # #393: Windows refuses to remove a file that is open
        path, real_open, real_remove, opened = self.dotenv(), open, os.remove, []

        def noted(name, *args, **kwargs):
            handle = real_open(name, *args, **kwargs)
            if name == path:
                opened.append(handle)
            return handle

        def as_windows(name):
            if name == path and not all(handle.closed for handle in opened):
                raise PermissionError(13, 'The process cannot access the file', name)
            real_remove(name)
        with mock.patch.object(credentials, 'open', noted, create=True), \
                mock.patch.object(credentials.os, 'remove', as_windows):
            result = credentials.migrate_dotenv([path], SERVER)
        self.assertTrue(opened, 'control')
        self.assertIsNone(result.reason)
        self.assertFalse(os.path.exists(path))

    def test_when_the_store_write_fails_nothing_is_deleted_and_a_reason_comes_back(self):
        path = self.dotenv()
        self.fake.altered_read = SENTINEL_2          # read-back differs
        result = credentials.migrate_dotenv([path], SERVER)
        self.assertIsNone(result.moved)
        self.assertTrue(result.reason)
        self.assertNotIn(SENTINEL, result.reason)
        self.assertEqual(self.text(path), f'OPENAI_API_KEY={SENTINEL}\n')
        self.assertEqual(credentials.migration_problem(), result.reason)

    def test_when_nothing_can_be_stored_at_all_nothing_is_deleted(self):
        path = self.dotenv()
        with mock.patch.object(credentials, '_store_in_file',
                               side_effect=credentials.CredentialWriteError('disk full')):
            self.fake.fail_set = keyring.errors.KeyringLocked('locked')
            result = credentials.migrate_dotenv([path], SERVER)
        self.assertIsNone(result.moved)
        self.assertEqual(result.reason, 'disk full')
        self.assertEqual(self.text(path), f'OPENAI_API_KEY={SENTINEL}\n')

    def test_a_leftover_config_key_is_migrated_and_reported_for_clearing(self):
        result = credentials.migrate_dotenv([], SERVER, config_key=SENTINEL_2)
        self.assertEqual(credentials.get(SERVER), SENTINEL_2)
        self.assertTrue(result.config_cleared)

    def test_the_env_file_wins_over_a_config_key_and_the_config_key_is_dropped(self):
        path = self.dotenv()
        result = credentials.migrate_dotenv([path], SERVER, config_key=SENTINEL_2)
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertTrue(result.config_cleared)

    def test_a_failed_migration_leaves_the_config_key_in_place(self):
        self.fake.altered_read = 'x'
        result = credentials.migrate_dotenv([], SERVER, config_key=SENTINEL_2)
        self.assertFalse(result.config_cleared)

    def test_nothing_to_migrate_touches_no_store(self):
        path = self.dotenv('o.env', 'OTHER=1\n')
        result = credentials.migrate_dotenv([path, os.path.join(self.tmp.name, 'missing.env')], SERVER)
        self.assertEqual((result.moved, result.reason, result.config_cleared), (None, None, False))
        self.assertEqual(self.fake.reads, 0)
        self.assertIsNone(credentials.migration_problem())

    def test_the_log_says_that_a_key_moved_and_never_what_it_was(self):
        path = self.dotenv()
        with self.assertLogs('whisperwriter.credentials', level='DEBUG') as logs:
            credentials.migrate_dotenv([path], SERVER)
        text = '\n'.join(logs.output)
        self.assertIn('moved 1 key', text)
        self.assertNotIn(SENTINEL, text)

    def test_candidates_are_the_bundle_folder_when_frozen(self):
        paths = credentials.dotenv_candidates(frozen=True, meipass=self.tmp.name, cwd=self.tmp.name)
        self.assertEqual(paths, [os.path.join(self.tmp.name, '.env')])

    def test_candidates_are_the_repo_root_in_development_and_the_working_folder_if_other(self):
        root = credentials.app_paths.bundle_dir(frozen=False)
        self.assertEqual(credentials.dotenv_candidates(frozen=False, cwd=root),
                         [os.path.join(root, '.env')])
        self.assertEqual(credentials.dotenv_candidates(frozen=False, cwd=self.tmp.name),
                         [os.path.join(root, '.env'), os.path.join(self.tmp.name, '.env')])


class StartupTest(CredentialsCase):
    """main._prepare_api_key(): what runs once at start-up, before any dictation."""

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication(sys.argv)
        from whisperwriter import main
        from whisperwriter.utils import ConfigManager
        self.main = main
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['model_options']['api']['base_url'] = SERVER
        self.api = cm.config['model_options']['api']
        patch = mock.patch.object(ConfigManager, '_instance', cm)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(ConfigManager, 'save_config')
        self.saved = patch.start()
        self.addCleanup(patch.stop)
        self.env = os.path.join(self.tmp.name, '.env')
        patch = mock.patch.object(credentials, 'dotenv_candidates', lambda *a, **k: [self.env])
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_dotenv_key_moves_to_the_store_and_the_cache_is_warm_afterwards(self):
        with open(self.env, 'w', encoding='utf-8') as handle:
            handle.write(f'OPENAI_API_KEY={SENTINEL}\n')
        self.main._prepare_api_key()
        self.assertFalse(os.path.exists(self.env))
        self.assertEqual(self.fake.data[('WhisperNib', 'api:https://whisper.example.com')], SENTINEL)
        reads = self.fake.reads
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertEqual(self.fake.reads, reads)

    def test_a_leftover_config_key_moves_and_the_configuration_is_saved_without_it(self):
        self.api['api_key'] = SENTINEL
        self.main._prepare_api_key()
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertIsNone(self.api['api_key'])
        self.saved.assert_called_once_with()

    def test_nothing_to_move_saves_nothing_and_still_warms_the_cache(self):
        credentials.store(SERVER, SENTINEL)
        credentials.reset_cache()
        self.main._prepare_api_key()
        self.saved.assert_not_called()
        for thread in threading.enumerate():
            if thread.name == 'credential-prefetch':
                thread.join(5)
        reads = self.fake.reads
        self.assertEqual(credentials.get(SERVER), SENTINEL)
        self.assertEqual(self.fake.reads, reads)

    def test_a_failed_migration_leaves_the_file_and_never_stops_the_start(self):
        with open(self.env, 'w', encoding='utf-8') as handle:
            handle.write(f'OPENAI_API_KEY={SENTINEL}\n')
        self.fake.altered_read = SENTINEL_2
        self.main._prepare_api_key()
        self.assertTrue(os.path.exists(self.env))
        self.assertTrue(credentials.migration_problem())

    def test_an_unexpected_error_is_logged_and_does_not_escape(self):
        with mock.patch.object(credentials, 'migrate_dotenv', side_effect=RuntimeError('boom')):
            self.main._prepare_api_key()

    def test_file_entries_are_adopted_when_the_store_has_become_available(self):
        self.use_no_keyring()
        credentials.store(SERVER, SENTINEL)
        keyring.set_keyring(self.fake)
        credentials.reset()
        self.main._prepare_api_key()
        self.assertFalse(os.path.exists(self.file))
        self.assertEqual(self.fake.data[('WhisperNib', 'api:https://whisper.example.com')], SENTINEL)


class KnownBackendTest(CredentialsCase):
    """known_backend(): where a key would go, WITHOUT probing the store (for pages that must not
    wait); None until something has probed it."""

    def test_nothing_is_probed_by_asking(self):
        self.assertIsNone(credentials.known_backend())
        self.assertEqual(self.fake.reads, 0)

    def test_after_a_probe_it_answers_like_backend(self):
        credentials.backend()
        self.assertEqual(credentials.known_backend(), credentials.backend())

    def test_a_store_that_is_known_missing_is_the_file(self):
        self.use_no_keyring()
        credentials.backend()
        self.assertEqual(credentials.known_backend(), credentials.Backend('file', self.file))

    def test_a_store_that_timed_out_is_the_file_while_it_is_left_alone(self):
        self.fake.read_delay = 3.0
        with mock.patch.object(credentials, 'KEYRING_TIMEOUT_S', 0.2):
            credentials.store(SERVER, SENTINEL)
        self.assertEqual(credentials.known_backend().name, 'file')


class BackendLabelTest(unittest.TestCase):
    def test_every_backend_has_a_label_that_is_not_its_code(self):
        for name in ('windows', 'secret_service', 'file', 'other'):
            self.assertNotEqual(credentials.backend_label(name), name)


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
