# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's key store and authentication (server/gateway/keys.py, server/gateway/keyctl.py,
server plan Task 11; #20): keys are random, shown once, stored only as a hash with a short visible
prefix, revocable, optionally expiring and restricted to models; a lookup cache lets a revocation
take effect within its TTL while expiry is checked on every request.

No test prints a key: assertions compare lengths, hashes and `assertNotIn` (whose failure message
would show the value, which for these throwaway keys is acceptable, but no line here prints one).

The gateway's dependencies live in server/requirements-dev.txt, not in the app's venv; without them
this module skips at class level (a module-level SkipTest would crash
tools/run_tests_parallel.py). CI's gateway-unit job sets REQUIRE_GATEWAY_DEPS=1.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_gateway_keys -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import logging
import os
import re
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MISSING = None
try:
    import fastapi  # noqa: F401
    from fastapi.testclient import TestClient

    from gateway import app as gateway_app
    from gateway import accounting, backends, config, keyctl, keys
except ImportError as _missing:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = ('gateway dependencies missing (%s); install server/requirements-dev.txt, see the '
               'module docstring' % _missing.name)

OWNER = ('github', 'subject-1')
OTHER = ('github', 'subject-2')
DAY = 86400


class Clock:
    """An injectable clock: the cache TTL and expiry are tested without sleeping."""

    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def bearer(key):
    return {'Authorization': 'Bearer ' + key}


@unittest.skipIf(MISSING, MISSING)
class KeysCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.db = os.path.join(self.tmp, 'keys.db')
        self.clock = Clock()

    def store(self, **kw):
        kw.setdefault('clock', self.clock)
        return keys.KeyStore(self.db, **kw)

    def client(self, backend=None, clock=True, **settings):
        values = {'backend': 'fake', 'key_db': self.db,
                  'key_file': os.path.join(self.tmp, 'absent')}
        values.update(settings)
        app = gateway_app.create_app(config.Settings(_env_file=None, **values),
                                     backend or backends.FakeBackend(),
                                     clock=self.clock if clock else None)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client


class KeyStoreTest(KeysCase):
    def test_db_stores_only_hash_and_prefix(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop')
        with open(self.db, 'rb') as f:
            blob = f.read()
        self.assertNotIn(key.encode(), blob)
        self.assertNotIn(key[len('wn_') + 8:].encode(), blob)   # nor the secret remainder
        self.assertIn(hashlib.sha256(key.encode()).hexdigest().encode(), blob)
        self.assertIn(key[3:11].encode(), blob)                  # the visible prefix
        row = sqlite3.connect(self.db).execute('SELECT prefix, hash FROM keys').fetchone()
        self.assertEqual(row[0], key[3:11])
        self.assertEqual(len(row[0]), 8)
        self.assertEqual(len(row[1]), 64)

    def test_key_format_and_uniqueness(self):
        store = self.store()
        issued = {store.issue(OWNER, 'k%d' % i) for i in range(20)}
        self.assertEqual(len(issued), 20)
        for key in issued:
            self.assertRegex(key, r'^wn_[A-Za-z0-9_-]{43}$')

    def test_issued_key_authenticates(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop')
        record = store.lookup(key)
        self.assertIsNotNone(record)
        self.assertEqual((record.owner_provider, record.owner_subject), OWNER)
        self.assertEqual(record.name, 'laptop')
        self.assertEqual(record.role, 'user')
        self.assertIsNone(record.allowed_models)
        self.assertEqual(record.prefix, key[3:11])
        self.assertIsNone(store.lookup(key[:-1] + ('A' if key[-1] != 'A' else 'B')))

    def test_malformed_presented_keys_are_rejected(self):
        store = self.store()
        store.issue(OWNER, 'laptop')
        for bad in ('', 'wn_', 'x' * 46, 'wn_' + 'A' * 42, 'wn_' + 'A' * 44, 'wn_' + '!' * 43,
                    'wn_' + 'A' * 100000, None, b'wn_' + b'A' * 43, 12):
            self.assertIsNone(store.lookup(bad))

    def test_lookup_compares_the_stored_hash_in_constant_time(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop')
        with mock.patch.object(keys.hmac, 'compare_digest', wraps=keys.hmac.compare_digest) as cmp:
            self.assertIsNotNone(self.store().lookup(key))   # a fresh store: cache miss
        self.assertTrue(cmp.called)

    def test_revoked_key_rejected_after_ttl(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop')
        record = store.list()[0]
        self.assertIsNotNone(store.lookup(key))               # now cached
        self.store().revoke(record.id)                        # another process revokes it
        self.clock.now += 29
        self.assertIsNotNone(store.lookup(key), 'still cached inside the 30 s TTL')
        self.clock.now += 2
        self.assertIsNone(store.lookup(key), 'rejected once the TTL has passed')
        self.assertIsNone(self.store().lookup(key))           # a cold cache sees it at once

    def test_revoke_in_the_same_process_takes_effect_at_once(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop')
        self.assertIsNotNone(store.lookup(key))
        self.assertTrue(store.revoke(store.list()[0].id))
        self.assertIsNone(store.lookup(key))

    def test_revoke_unknown_id_and_twice(self):
        store = self.store()
        store.issue(OWNER, 'laptop')
        key_id = store.list()[0].id
        self.assertFalse(store.revoke(key_id + 100))
        self.assertTrue(store.revoke(key_id))
        first = store.list()[0].revoked
        self.clock.now += 100
        self.assertTrue(store.revoke(key_id))
        self.assertEqual(store.list()[0].revoked, first, 'the first revocation time is kept')

    def test_expired_key_rejected_even_when_cached(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop', expires=self.clock.now + 10)
        self.assertIsNotNone(store.lookup(key))               # cached, valid
        self.clock.now += 11                                  # well inside the 30 s TTL
        self.assertIsNone(store.lookup(key))
        self.assertIsNone(self.store().lookup(key))

    def test_issue_validates_its_arguments(self):
        store = self.store()
        with self.assertRaises(ValueError):
            store.issue(OWNER, '')
        with self.assertRaises(ValueError):
            store.issue(OWNER, 'k', expires=self.clock.now - 1)
        with self.assertRaises(ValueError):
            store.issue(OWNER, 'k', allowed_models='whisper-tiny')   # a string, not a list
        with self.assertRaises(ValueError):
            store.issue(OWNER, 'k', role='root')
        with self.assertRaises(ValueError):
            store.issue(('', 'x'), 'k')
        self.assertEqual(store.list(), [])

    def test_allowed_models_round_trip(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop', allowed_models=['a', 'b'])
        record = store.lookup(key)
        self.assertEqual(record.allowed_models, ('a', 'b'))
        self.assertTrue(record.allows_model('a'))
        self.assertFalse(record.allows_model('c'))
        self.assertFalse(record.allows_model(None))
        free = store.lookup(store.issue(OWNER, 'free'))
        self.assertTrue(free.allows_model('anything'))
        self.assertTrue(free.allows_model(None))

    def test_list_filters_by_owner_and_never_has_the_hash(self):
        store = self.store()
        store.issue(OWNER, 'a')
        store.issue(OTHER, 'b')
        self.assertEqual({r.name for r in store.list()}, {'a', 'b'})
        self.assertEqual([r.name for r in store.list(owner=OTHER)], ['b'])
        self.assertFalse(hasattr(store.list()[0], 'hash'))

    def test_list_can_be_limited_newest_first_and_counted(self):
        store = self.store()
        for i in range(6):
            store.issue(OWNER, 'k%d' % i)
        store.issue(OTHER, 'other')
        self.assertEqual([r.name for r in store.list(limit=3, newest_first=True)],
                         ['other', 'k5', 'k4'])
        self.assertEqual([r.name for r in store.list(owner=OWNER, limit=2)], ['k0', 'k1'])
        self.assertEqual(len(store.list()), 7)
        self.assertEqual(store.count(), 7)

    def test_get_returns_one_record_or_none(self):
        store = self.store()
        store.issue(OWNER, 'a')
        record = store.list()[0]
        self.assertEqual(store.get(record.id), record)
        self.assertIsNone(store.get(record.id + 100))

    def test_issue_with_max_active_counts_only_active_keys(self):
        store = self.store()
        store.issue(OWNER, 'a', max_active=2)
        store.issue(OWNER, 'b', max_active=2)
        with self.assertRaises(keys.KeyLimitError):
            store.issue(OWNER, 'c', max_active=2)
        self.assertEqual([r.name for r in store.list()], ['a', 'b'])      # nothing was written
        store.issue(OTHER, 'someone-else', max_active=2)          # the cap is per owner
        store.revoke(store.list(owner=OWNER)[0].id)                # revoked keys free a place
        store.issue(OWNER, 'd', max_active=2)
        store.issue(OTHER, 'short', expires=self.clock.now + DAY, max_active=2)   # OTHER: 2 held
        with self.assertRaises(keys.KeyLimitError):
            store.issue(OTHER, 'third', max_active=2)
        self.clock.now += 2 * DAY                                  # expired keys free a place
        store.issue(OTHER, 'fourth', max_active=2)

    def test_issue_with_max_active_is_atomic_under_concurrency(self):
        # the window between "count" and "insert" is widened on purpose: a store that counts
        # first and inserts later lets every thread through
        store = self.store()
        real_hash = keys._hash

        def slow_hash(key):
            time.sleep(0.05)
            return real_hash(key)

        outcomes = []
        barrier = threading.Barrier(8)

        def attempt(i):
            barrier.wait()
            try:
                store.issue(OWNER, 'k%d' % i, max_active=3)
                outcomes.append('ok')
            except keys.KeyLimitError:
                outcomes.append('limit')

        with mock.patch.object(keys, '_hash', slow_hash):
            threads = [threading.Thread(target=attempt, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertEqual(sorted(outcomes), ['limit'] * 5 + ['ok'] * 3)
        self.assertEqual(len(store.list()), 3)

    def test_ids_are_not_reused_after_revocation(self):
        store = self.store()
        store.issue(OWNER, 'a')
        first = store.list()[0].id
        store.revoke(first)
        store.issue(OWNER, 'b')
        self.assertNotEqual({r.id for r in store.list() if r.name == 'b'}, {first})

    def test_db_is_created_0600_even_under_a_permissive_umask(self):
        old = os.umask(0)
        try:
            self.store()
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(os.stat(self.db).st_mode), 0o600)

    def test_open_without_create_refuses_a_missing_or_foreign_file(self):
        with self.assertRaises(keys.KeyConfigError):
            keys.KeyStore(self.db, create=False)
        self.assertFalse(os.path.exists(self.db), 'a typo in the path must not create a store')
        with open(self.db, 'wb') as f:
            f.write(b'this is not a database' * 50)
        with self.assertRaises(keys.KeyConfigError):
            keys.KeyStore(self.db, create=False)


class WalTest(KeysCase):
    """#43: the key store, the usage/audit tables and the administrators table are one shared
    SQLite file written by the gateway, the account service and keyctl (separate processes, in
    Compose separate containers on one volume). Write-ahead logging lets readers and the one
    writer work at the same time instead of excluding each other, and a busy timeout makes a
    writer wait for another's commit instead of failing."""

    def mode(self, path):
        with contextlib.closing(sqlite3.connect(path)) as db:
            return db.execute('PRAGMA journal_mode').fetchone()[0]

    def test_a_new_key_store_is_in_wal_mode(self):
        self.store()
        self.assertEqual(self.mode(self.db), 'wal')

    def test_every_connection_is_wal_with_a_busy_timeout(self):
        self.store()
        with contextlib.closing(keys.connect(self.db)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
            self.assertGreaterEqual(db.execute('PRAGMA busy_timeout').fetchone()[0], 5000)

    def test_a_store_made_before_this_version_is_converted_on_open(self):
        with contextlib.closing(sqlite3.connect(self.db)) as db, db:
            db.execute('PRAGMA journal_mode=DELETE')
            db.execute('CREATE TABLE unrelated (x)')
        self.assertEqual(self.mode(self.db), 'delete')
        self.store()
        self.assertEqual(self.mode(self.db), 'wal')

    def test_the_accounting_and_admin_tables_open_in_wal_too(self):
        from accounts import admins
        separate = os.path.join(self.tmp, 'accounting.db')
        accounting.Accounting(separate)
        self.assertEqual(self.mode(separate), 'wal')
        shared = os.path.join(self.tmp, 'shared.db')
        admins.Admins(shared)
        self.assertEqual(self.mode(shared), 'wal')

    def test_a_writer_waits_for_another_writers_commit(self):
        store = self.store()
        locked, release = threading.Event(), threading.Event()

        def hold():
            with contextlib.closing(keys.connect(self.db)) as db:
                db.execute('BEGIN IMMEDIATE')
                locked.set()
                release.wait(5)
                db.rollback()

        holder = threading.Thread(target=hold, daemon=True)
        holder.start()
        self.assertTrue(locked.wait(5))
        threading.Timer(0.3, release.set).start()
        started = time.monotonic()
        key = store.issue(OWNER, 'laptop')        # blocks on the lock, then succeeds
        self.assertGreaterEqual(time.monotonic() - started, 0.25)
        self.assertTrue(key)
        holder.join(5)

    def test_a_reader_is_not_blocked_by_a_writer(self):
        store = self.store()
        store.issue(OWNER, 'laptop')
        with contextlib.closing(keys.connect(self.db)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            writer.execute("INSERT INTO keys (prefix, hash, owner_provider, owner_subject, name,"
                           " created, role) VALUES ('p', 'h', 'x', 'y', 'n', 1, 'user')")
            with contextlib.closing(sqlite3.connect(self.db, timeout=0)) as reader:
                # an uncommitted write is invisible, and does not block the read
                self.assertEqual(reader.execute('SELECT COUNT(*) FROM keys').fetchone()[0], 1)
            writer.rollback()


class GatewayAuthTest(KeysCase):
    def test_issued_key_authenticates(self):
        key = self.store().issue(OWNER, 'laptop')
        client = self.client()
        self.assertEqual(client.get('/v1/models', headers=bearer(key)).status_code, 200)
        self.assertEqual(client.get('/v1/models').status_code, 401)
        self.assertEqual(client.get('/v1/models', headers=bearer(key + 'x')).status_code, 401)
        self.assertEqual(client.get('/v1/models', headers={'Authorization': key}).status_code, 401)
        self.assertEqual(client.get('/health').status_code, 200)

    def test_the_capabilities_name_only_the_models_of_the_key(self):
        store = self.store()
        client = self.client(backends.FakeBackend(model_ids=('a', 'b')))
        for allowed, listed in ((None, ['a', 'b']), (['b'], ['b']), (['c'], [])):
            key = store.issue(OWNER, 'k', allowed_models=allowed)
            reply = client.get('/v1/capabilities', headers=bearer(key))
            self.assertEqual((reply.status_code, reply.json()['transcription_models']), (200, listed))

    def test_a_key_learns_nothing_of_a_model_that_it_may_not_use(self):
        """#466: neither from the details nor from another name of the model."""
        store = self.store()
        client = self.client(backends.FakeBackend(model_ids=('a', 'hidden-model')),
                             model_aliases={'old-a': 'a', 'hidden-old': 'hidden-model'})
        full = client.get('/v1/capabilities', headers=bearer(store.issue(OWNER, 'all')))
        self.assertIn('hidden-old', full.text)      # control
        key = store.issue(OWNER, 'k', allowed_models=['a'])
        reply = client.get('/v1/capabilities', headers=bearer(key))
        self.assertEqual([entry['id'] for entry in reply.json()['model_details']], ['a'])
        self.assertEqual(reply.json()['model_details'][0]['aliases'], ['old-a'])
        self.assertNotIn('hidden', reply.text)

        def ask(model):
            return client.post('/v1/audio/transcriptions', headers=bearer(key), data={'model': model},
                               files={'file': ('a.wav', b'RIFF', 'audio/wav')})
        self.assertEqual(ask('old-a').status_code, 200)
        answers = [ask(name) for name in ('hidden-old', 'hidden-model', 'no-such-model')]
        self.assertEqual([answer.status_code for answer in answers], [403] * 3)
        self.assertEqual(len({answer.text for answer in answers}), 1)

    def test_a_key_issued_after_start_works_without_a_restart(self):
        self.store()
        client = self.client()
        key = self.store().issue(OWNER, 'late')
        self.assertEqual(client.get('/v1/models', headers=bearer(key)).status_code, 200)

    def test_revoked_key_is_401_after_the_ttl_and_the_body_does_not_echo_it(self):
        store = self.store()
        key = store.issue(OWNER, 'laptop')
        client = self.client()
        self.assertEqual(client.get('/v1/models', headers=bearer(key)).status_code, 200)
        store.revoke(store.list()[0].id)
        self.clock.now += 31
        reply = client.get('/v1/models', headers=bearer(key))
        self.assertEqual(reply.status_code, 401)
        self.assertEqual(reply.json()['error']['type'], 'authentication_error')
        self.assertNotIn(key, reply.text)

    def test_expired_key_is_401_even_when_cached(self):
        key = self.store().issue(OWNER, 'laptop', expires=self.clock.now + 5)
        client = self.client()
        self.assertEqual(client.get('/v1/models', headers=bearer(key)).status_code, 200)
        self.clock.now += 6
        self.assertEqual(client.get('/v1/models', headers=bearer(key)).status_code, 401)

    def test_model_not_allowed_is_403(self):
        key = self.store().issue(OWNER, 'small', allowed_models=['fake-whisper'])
        backend = backends.FakeBackend(model_ids=('fake-whisper', 'big-model'))
        client = self.client(backend, default_model='fake-whisper')
        wav = b'RIFF....WAVEfmt '
        files = {'file': ('a.wav', wav, 'audio/wav')}

        denied = client.post('/v1/audio/transcriptions', files=files, headers=bearer(key),
                             data={'model': 'big-model'})
        self.assertEqual(denied.status_code, 403)
        error = denied.json()['error']
        self.assertEqual(error['type'], 'permission_error')
        self.assertEqual(error['code'], 'model_not_allowed')
        self.assertNotIn('big-model', denied.text, 'an error never echoes a field value')
        self.assertEqual(backend.calls, [], 'the backend is never called for a denied model')

        allowed = client.post('/v1/audio/transcriptions', files=files, headers=bearer(key),
                              data={'model': 'fake-whisper'})
        self.assertEqual(allowed.status_code, 200)
        # No model named: the gateway's default model is the one that would be used.
        default = client.post('/v1/audio/transcriptions', files=files, headers=bearer(key))
        self.assertEqual(default.status_code, 200)
        self.assertEqual(len(backend.calls), 2)

    def test_whisper_1_is_checked_as_the_default_model_it_means(self):      # #109
        files = {'file': ('a.wav', b'RIFF....WAVEfmt ', 'audio/wav')}
        key = self.store().issue(OWNER, 'small', allowed_models=['fake-whisper'])
        backend = backends.FakeBackend(model_ids=('fake-whisper', 'big-model'))
        client = self.client(backend, default_model='fake-whisper')
        ok = client.post('/v1/audio/transcriptions', files=files, headers=bearer(key),
                         data={'model': 'whisper-1'})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(backend.calls[-1]['model'], 'fake-whisper')

        # A key restricted to some other model than the default may not use the alias.
        other = self.store().issue(OWNER, 'big', allowed_models=['big-model'])
        denied = client.post('/v1/audio/transcriptions', files=files, headers=bearer(other),
                             data={'model': 'whisper-1'})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()['error']['code'], 'model_not_allowed')
        self.assertEqual(len(backend.calls), 1)

    def test_an_unknown_model_lists_only_the_models_the_key_may_use(self):  # #109
        key = self.store().issue(OWNER, 'small', allowed_models=['fake-whisper', 'ghost'])
        backend = backends.FakeBackend(model_ids=('fake-whisper', 'big-model'))
        client = self.client(backend, default_model='fake-whisper')
        reply = client.post('/v1/audio/transcriptions', headers=bearer(key),
                            files={'file': ('a.wav', b'x', 'audio/wav')}, data={'model': 'ghost'})
        self.assertEqual(reply.status_code, 422)
        self.assertIn('fake-whisper', reply.json()['error']['message'])
        self.assertNotIn('big-model', reply.text, 'a restricted key is not told the other models')

    def test_restricted_key_without_a_resolvable_model_is_403(self):
        key = self.store().issue(OWNER, 'small', allowed_models=['fake-whisper'])
        client = self.client()      # no default_model: the backend would pick one itself
        reply = client.post('/v1/audio/transcriptions', headers=bearer(key),
                            files={'file': ('a.wav', b'x', 'audio/wav')})
        self.assertEqual(reply.status_code, 403)

    def test_models_listing_is_limited_to_the_allowed_models(self):
        key = self.store().issue(OWNER, 'small', allowed_models=['fake-whisper'])
        free = self.store().issue(OWNER, 'free')
        client = self.client(backends.FakeBackend(model_ids=('fake-whisper', 'big-model')))
        ids = lambda k: [m['id'] for m in client.get('/v1/models', headers=bearer(k)).json()['data']]
        self.assertEqual(ids(key), ['fake-whisper'])
        self.assertEqual(ids(free), ['fake-whisper', 'big-model'])

    def test_no_db_and_no_key_file_refuses_to_start(self):
        settings = config.Settings(_env_file=None, backend='fake',
                                   key_file=os.path.join(self.tmp, 'absent'))
        with self.assertRaises(gateway_app.KeyConfigError):
            gateway_app.create_app(settings, backends.FakeBackend())

    def test_configured_but_missing_db_refuses_to_start_and_is_not_created(self):
        for allow in ('', '1'):
            settings = config.Settings(_env_file=None, backend='fake', key_db=self.db,
                                       key_file=os.path.join(self.tmp, 'absent'),
                                       allow_no_auth=allow)
            with self.assertRaises(gateway_app.KeyConfigError, msg=allow):
                gateway_app.create_app(settings, backends.FakeBackend())
        self.assertFalse(os.path.exists(self.db))

    def test_an_empty_store_starts_and_rejects_everyone(self):
        self.store()        # created, no keys yet (the account service will issue them)
        client = self.client()
        self.assertEqual(client.get('/v1/models', headers=bearer('wn_' + 'A' * 43)).status_code, 401)
        self.assertEqual(client.get('/v1/models').status_code, 401)

    def test_allow_no_auth_exactly_1(self):
        absent = os.path.join(self.tmp, 'absent')
        for value in ('true', 'yes', '01', ' 1'):
            settings = config.Settings(_env_file=None, backend='fake', key_file=absent,
                                       allow_no_auth=value)
            with self.assertRaises(gateway_app.KeyConfigError, msg=value):
                gateway_app.create_app(settings, backends.FakeBackend())
        settings = config.Settings(_env_file=None, backend='fake', key_file=absent, allow_no_auth='1')
        client = TestClient(gateway_app.create_app(settings, backends.FakeBackend()))
        self.assertEqual(client.get('/v1/models').status_code, 200)

    def test_allow_no_auth_does_not_open_a_store_that_exists(self):
        self.store()
        client = self.client(allow_no_auth='1')
        self.assertEqual(client.get('/v1/models').status_code, 401)

    def test_static_key_file_still_works_next_to_the_store(self):
        key_file = os.path.join(self.tmp, 'static-keys')
        with open(key_file, 'w', encoding='utf-8') as f:
            f.write('static-key-0123456789\n')
        stored = self.store().issue(OWNER, 'laptop')
        client = self.client(key_file=key_file)
        self.assertEqual(client.get('/v1/models', headers=bearer('static-key-0123456789')).status_code, 200)
        self.assertEqual(client.get('/v1/models', headers=bearer(stored)).status_code, 200)
        self.assertEqual(client.get('/v1/models', headers=bearer('static-key-wrong')).status_code, 401)

    def test_a_presented_key_is_never_logged(self):
        key = self.store().issue(OWNER, 'laptop')
        client = self.client()
        bad = 'wn_' + 'Z' * 43
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            client.get('/v1/models', headers=bearer(key))
            client.get('/v1/models', headers=bearer(bad))
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        self.assertNotIn(key, stream.getvalue())
        self.assertNotIn(bad, stream.getvalue())


class KeyctlTest(KeysCase):
    def run_keyctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        root = logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(logging.DEBUG)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = keyctl.main(['--db', self.db, *argv])
        finally:
            root.removeHandler(handler)
            root.setLevel(old)
        return code, out.getvalue(), err.getvalue(), stream.getvalue()

    def test_issue_prints_the_key_once_on_stdout_and_a_warning_on_stderr(self):
        code, out, err, logged = self.run_keyctl('issue', '--owner', 'github:subject-1',
                                                 '--name', 'laptop', '--expires-days', '30',
                                                 '--models', 'a,b')
        self.assertEqual(code, 0)
        key = out.strip()
        self.assertRegex(key, r'^wn_[A-Za-z0-9_-]{43}$')
        self.assertEqual(out.count(key), 1)
        self.assertEqual(out, key + '\n', 'stdout holds the key and nothing else')
        self.assertNotIn(key, err)
        self.assertNotIn(key, logged)
        self.assertIn('not be shown again', err)
        real = keys.KeyStore(self.db)     # keyctl runs on the real clock
        record = real.lookup(key)
        self.assertEqual((record.owner_provider, record.owner_subject), ('github', 'subject-1'))
        self.assertEqual(record.allowed_models, ('a', 'b'))
        self.assertEqual(record.expires, real.list()[0].expires)
        self.assertGreater(record.expires, record.created + 29 * DAY)

    def test_keyctl_list_never_prints_full_keys(self):
        keys_issued = []
        for name in ('one', 'two'):
            keys_issued.append(self.run_keyctl('issue', '--owner', 'github:s', '--name', name)[1].strip())
        code, out, err, logged = self.run_keyctl('list')
        self.assertEqual(code, 0)
        for key in keys_issued:
            self.assertNotIn(key, out + err + logged)
            self.assertNotIn(key[11:], out + err + logged, 'not even the secret remainder')
            self.assertIn('wn_' + key[3:11], out)
        self.assertIn('one', out)
        self.assertIn('two', out)

    def test_list_shows_revoked_and_expired_status(self):
        key = self.run_keyctl('issue', '--owner', 'github:s', '--name', 'gone')[1].strip()
        self.run_keyctl('issue', '--owner', 'github:s', '--name', 'live')
        key_id = self.store().list()[0].id
        self.assertEqual(self.run_keyctl('revoke', str(key_id))[0], 0)
        out = self.run_keyctl('list')[1]
        gone = [line for line in out.splitlines() if 'gone' in line][0]
        live = [line for line in out.splitlines() if 'live' in line][0]
        self.assertIn('revoked', gone)
        self.assertIn('active', live)
        self.assertIsNone(self.store().lookup(key))

    def test_revoke_unknown_id_fails(self):
        self.run_keyctl('issue', '--owner', 'github:s', '--name', 'a')
        code, out, err, _ = self.run_keyctl('revoke', '9999')
        self.assertNotEqual(code, 0)
        self.assertEqual(out, '')

    def audit_rows(self, action=None, path=None):
        return accounting.Accounting(path or self.db).audit_rows(action)

    def test_issue_and_revoke_are_audited_by_id_and_prefix_only(self):
        key = self.run_keyctl('issue', '--owner', 'github:s', '--name', 'laptop')[1].strip()
        record = self.store().lookup(key)
        self.assertEqual([(r.actor, r.target, r.detail) for r in self.audit_rows('key_issued')],
                         [('keyctl', 'key:%d' % record.id, {'prefix': 'wn_' + key[3:11]})])
        self.assertEqual(self.audit_rows('key_revoked'), [])
        self.assertEqual(self.run_keyctl('revoke', str(record.id))[0], 0)
        self.assertEqual([(r.actor, r.target, r.detail) for r in self.audit_rows('key_revoked')],
                         [('keyctl', 'key:%d' % record.id, {'prefix': 'wn_' + key[3:11]})])
        with open(self.db, 'rb') as f:
            self.assertNotIn(key.encode(), f.read())

    def test_revoking_twice_or_an_unknown_id_audits_nothing_more(self):
        self.run_keyctl('issue', '--owner', 'github:s', '--name', 'a')
        key_id = self.store().list()[0].id
        self.run_keyctl('revoke', str(key_id))
        self.run_keyctl('revoke', str(key_id))
        self.assertEqual(self.run_keyctl('revoke', '9999')[0], 1)
        self.assertEqual(len(self.audit_rows('key_revoked')), 1)

    def test_revoke_owner_revokes_every_active_key_of_that_owner_and_audits_each(self):
        gone = self.run_keyctl('issue', '--owner', 'github:s1', '--name', 'old')[1].strip()
        self.run_keyctl('revoke', str(self.store().list()[0].id))     # already revoked before
        keys_s1 = [self.run_keyctl('issue', '--owner', 'github:s1', '--name', n)[1].strip()
                   for n in ('a', 'b')]
        keep = self.run_keyctl('issue', '--owner', 'github:s2', '--name', 'other')[1].strip()
        real = self.store()
        wanted = sorted('key:%d' % r.id for r in real.list(owner=('github', 's1'))
                        if r.name in ('a', 'b'))
        before = len(self.audit_rows('key_revoked'))
        code, out, err, _ = self.run_keyctl('revoke', '--owner', 'github:s1')
        self.assertEqual(code, 0, err)
        self.assertIn('revoked 2', out)
        real = self.store()
        for key in keys_s1 + [gone]:
            self.assertIsNone(real.lookup(key))
        self.assertIsNotNone(real.lookup(keep))                      # another owner: untouched
        rows = self.audit_rows('key_revoked')[before:]
        self.assertEqual(sorted(r.target for r in rows), wanted)     # one row per key, no more
        self.assertEqual({r.actor for r in rows}, {'keyctl'})
        with open(self.db, 'rb') as f:
            blob = f.read()
        for key in keys_s1:
            self.assertNotIn(key.encode(), blob)

    def test_revoke_owner_with_nothing_to_revoke_fails_and_audits_nothing(self):
        self.run_keyctl('issue', '--owner', 'github:s1', '--name', 'a')
        before = len(self.audit_rows())
        code, out, err, _ = self.run_keyctl('revoke', '--owner', 'github:nobody')
        self.assertEqual((code, out), (1, ''))
        self.assertEqual(len(self.audit_rows()), before)

    def test_revoke_needs_exactly_one_of_id_and_owner(self):
        self.run_keyctl('issue', '--owner', 'github:s1', '--name', 'a')
        key_id = str(self.store().list()[0].id)
        for argv in (('revoke',), ('revoke', key_id, '--owner', 'github:s1'),
                     ('revoke', '--owner', 'nocolon')):
            self.assertEqual(self.run_keyctl(*argv)[0], 2, argv)
        self.assertEqual(self.store().list()[0].status(time.time()), 'active')

    def test_audit_goes_to_the_accounting_database_when_one_is_named(self):
        other = os.path.join(self.tmp, 'accounting.db')
        self.run_keyctl('--accounting-db', other, 'issue', '--owner', 'github:s', '--name', 'a')
        self.assertEqual(len(self.audit_rows('key_issued', other)), 1)
        self.assertFalse(os.path.exists(other) and os.stat(other).st_mode & 0o077,
                         'a database of its own is private')
        with mock.patch.dict(os.environ, {'WHISPERNIB_ACCOUNTING_DB': other}):
            self.run_keyctl('issue', '--owner', 'github:s', '--name', 'b')
        self.assertEqual(len(self.audit_rows('key_issued', other)), 2)
        self.assertEqual(self.audit_rows('key_issued'), [])

    def test_bad_arguments_exit_2_and_create_nothing(self):
        for argv in (('issue', '--owner', 'nocolon', '--name', 'a'),
                     ('issue', '--owner', 'github:s', '--name', ''),
                     ('issue', '--owner', 'github:s', '--name', 'a', '--expires-days', '0')):
            code, out, err, _ = self.run_keyctl(*argv)
            self.assertEqual(code, 2, argv)
            self.assertEqual(out, '')
        self.assertEqual(self.store().list(), [])

    def test_db_defaults_from_the_environment(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {'WHISPERNIB_KEY_DB': self.db}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = keyctl.main(['issue', '--owner', 'github:s', '--name', 'env'])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.store().list()), 1)

    def test_subprocess_entry_point(self):
        import subprocess
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            [os.path.join(REPO, 'server'), os.path.join(REPO, 'src')]))
        run = subprocess.run([sys.executable, '-m', 'gateway.keyctl', '--db', self.db, 'issue',
                              '--owner', 'github:s', '--name', 'sub'],
                             capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(run.stdout.strip()), 46)
        self.assertTrue(re.match(r'^wn_', run.stdout))


if __name__ == '__main__':
    unittest.main()
