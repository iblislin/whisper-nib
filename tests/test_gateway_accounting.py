# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's accounting and audit records (server/gateway/accounting.py, server plan Task 13;
#20, server/DESIGN-accounts.md): per-key daily usage written after the response, and an audit log
with an allow-listed detail. Neither ever holds transcript text, audio, prompts, hotwords,
post-processing rules or a key.

Determinism: a test that needs a background write to have happened waits on an event the write
itself sets (bounded by WAIT), never on a sleep. The only timed assertion is "the response does
not wait for a slow write", whose slow write is 1 s against a 0.3 s bound.

Without the gateway's dependencies this module skips at class level (a module-level SkipTest
would crash tools/run_tests_parallel.py); CI's gateway-unit job sets REQUIRE_GATEWAY_DEPS=1.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_gateway_accounting -v
"""
import io
import json
import logging
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MISSING = None
try:
    import fastapi  # noqa: F401
    import uvicorn
    from fastapi.testclient import TestClient

    from gateway import accounting, backends, config, keys
    from gateway import app as gateway_app
except ImportError as _missing:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = ('gateway dependencies missing (%s); install server/requirements-dev.txt, see the '
               'module docstring' % _missing.name)

DAY = 86400
NOON = 1_800_000_000 - (1_800_000_000 % DAY) + 12 * 3600    # 12:00 UTC on some day
WAIT = 5
OWNER = ('github', 'subject-1')


class Clock:
    def __init__(self, now=float(NOON)):
        self.now = now

    def __call__(self):
        return self.now


def tiny_wav(seconds=0.2, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b'\0\0' * int(rate * seconds))
    return buf.getvalue()


def day_string(now):
    return time.strftime('%Y-%m-%d', time.gmtime(now))


def bearer(key):
    return {'Authorization': 'Bearer ' + key}


def post(client, key, data=None, audio=None):
    files = {'file': ('a.wav', tiny_wav() if audio is None else audio, 'audio/wav')}
    return client.post('/v1/audio/transcriptions', data=data or {}, files=files,
                       headers=bearer(key))


@unittest.skipIf(MISSING, MISSING)
class AccountingCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.db = os.path.join(self.tmp, 'keys.db')
        self.clock = Clock()
        self.store = keys.KeyStore(self.db, clock=self.clock)
        self.key = self.store.issue(OWNER, 'laptop')
        self.key_id = self.store.list()[0].id

    def settings(self, **overrides):
        values = {'backend': 'fake', 'key_db': self.db,
                  'key_file': os.path.join(self.tmp, 'absent')}
        values.update(overrides)
        return config.Settings(_env_file=None, **values)

    def app(self, backend=None, accounting_obj=None, **overrides):
        return gateway_app.create_app(self.settings(**overrides),
                                      backend or backends.FakeBackend(), clock=self.clock,
                                      accounting_obj=accounting_obj)

    def client(self, backend=None, accounting_obj=None, **overrides):
        client = TestClient(self.app(backend, accounting_obj, **overrides))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def book(self):
        return accounting.Accounting(self.db, clock=self.clock)

    def capture_logs(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(logging.DEBUG)
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)

        def restore():
            root.removeHandler(handler)
            root.setLevel(old_level)
        self.addCleanup(restore)
        return stream


# ---- the store -------------------------------------------------------------------------------

class UsageStoreTest(AccountingCase):
    def test_usage_accumulates_per_key_per_day(self):
        book = self.book()
        book.record_usage(self.key_id, 2.0, 0.5, 200)
        book.record_usage(self.key_id, 3.0, 0.25, 200)
        book.record_usage(self.key_id + 1, 9.0, 9.0, 200)    # another key: its own row
        rows = {r.key_id: r for r in book.usage_rows()}
        mine = rows[self.key_id]
        self.assertEqual((mine.day, mine.requests, mine.errors), (day_string(NOON), 2, 0))
        self.assertAlmostEqual(mine.audio_s, 5.0)
        self.assertAlmostEqual(mine.decode_s, 0.75)
        self.assertEqual(rows[self.key_id + 1].requests, 1)

    def test_a_failed_request_counts_as_an_error(self):
        book = self.book()
        for status in (200, 422, 429, 503):
            book.record_usage(self.key_id, 0.0, 0.0, status)
        row = book.usage_rows(self.key_id)[0]
        self.assertEqual((row.requests, row.errors), (4, 3))

    def test_the_day_rolls_over_at_utc_midnight(self):
        book = self.book()
        book.record_usage(self.key_id, 1.0, 0.1, 200)
        self.clock.now = NOON + 12 * 3600    # 00:00 UTC the next day
        book.record_usage(self.key_id, 1.0, 0.1, 200)
        days = [r.day for r in book.usage_rows(self.key_id)]
        self.assertEqual(days, [day_string(NOON), day_string(NOON + DAY)])

    def test_usage_survives_a_restart(self):
        self.book().record_usage(self.key_id, 4.0, 1.0, 200)
        again = accounting.Accounting(self.db, clock=self.clock)    # a new process, same file
        again.record_usage(self.key_id, 1.0, 1.0, 200)
        row = again.usage_rows(self.key_id)[0]
        self.assertEqual(row.requests, 2)
        self.assertAlmostEqual(row.audio_s, 5.0)

    def test_the_tables_live_next_to_the_keys_and_leave_them_alone(self):
        self.book().record_usage(self.key_id, 1.0, 1.0, 200)
        with sqlite3.connect(self.db) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            version = db.execute('PRAGMA user_version').fetchone()[0]
        self.assertLessEqual({'keys', 'usage_daily', 'audit'}, tables)
        self.assertEqual(version, keys.SCHEMA_VERSION)
        self.assertEqual(self.store.lookup(self.key).id, self.key_id)    # the keys still work

    def test_garbage_is_refused_not_stored(self):
        book = self.book()
        for args in ((self.key_id, -1.0, 0.0, 200), (self.key_id, 0.0, -1.0, 200),
                     (self.key_id, float('nan'), 0.0, 200), (self.key_id, 0.0, 0.0, 99),
                     ('1; DROP TABLE keys', 0.0, 0.0, 200)):
            with self.assertRaises(ValueError, msg=repr(args)):
                book.record_usage(*args)
        self.assertEqual(book.usage_rows(), [])


class AuditStoreTest(AccountingCase):
    def test_an_audit_row_is_written(self):
        self.book().audit('github:subject-1', 'key_issued', 'key:%d' % self.key_id,
                          name='laptop', prefix='wn_abcd1234', expires=NOON + DAY,
                          allowed_models=['m1', 'm2'])
        row = self.book().audit_rows()[0]
        self.assertEqual((row.ts, row.actor, row.action, row.target),
                         (NOON, 'github:subject-1', 'key_issued', 'key:%d' % self.key_id))
        self.assertEqual(row.detail, {'name': 'laptop', 'prefix': 'wn_abcd1234',
                                      'expires': NOON + DAY, 'allowed_models': ['m1', 'm2']})

    def test_audit_detail_allow_list(self):
        book = self.book()
        for detail in ({'transcript': 'hello'}, {'name': 'ok', 'prompt': 'x'}, {'key': 'x'},
                       {'hotwords': 'x'}, {'Name': 'x'}):
            with self.assertRaises(ValueError, msg=repr(detail)):
                book.audit('system', 'admin_action', 'x', **detail)
        self.assertEqual(book.audit_rows(), [])    # a refused call leaves no row behind
        for allowed in ('name', 'prefix', 'expires', 'allowed_models', 'limit', 'old', 'new',
                        'result'):
            book.audit('system', 'limit_changed', 'x', **{allowed: 'v'})
        self.assertEqual(len(book.audit_rows()), 8)

    def test_audit_action_must_be_known(self):
        book = self.book()
        for action in ('sign_in', 'key_issued', 'key_revoked', 'key_expired', 'limit_changed',
                       'admin_action'):
            book.audit('system', action, 'x')
        for action in ('delete_everything', '', 'SIGN_IN', None):
            with self.assertRaises(ValueError, msg=repr(action)):
                book.audit('system', action, 'x')
        self.assertEqual(len(book.audit_rows()), 6)

    def test_audit_refuses_a_value_that_looks_like_a_key(self):
        book = self.book()
        leaked = 'wn_' + 'A' * 43
        for kwargs in ({'name': leaked}, {'name': 'note ' + leaked}, {'old': [leaked]}):
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                book.audit('system', 'admin_action', 'x', **kwargs)
        with self.assertRaises(ValueError):
            book.audit(leaked, 'admin_action', 'x')
        with self.assertRaises(ValueError):
            book.audit('system', 'admin_action', leaked)
        self.assertEqual(book.audit_rows(), [])
        book.audit('system', 'key_issued', 'x', prefix='wn_AAAAAAAA')    # a prefix is fine
        self.assertEqual(len(book.audit_rows()), 1)

    def test_audit_detail_values_are_plain_data(self):
        book = self.book()
        for bad in (object(), {'a': 1}, 'x' * 1000, ['a'] * 200, [1], b'raw'):
            with self.assertRaises(ValueError, msg=repr(bad)[:40]):
                book.audit('system', 'admin_action', 'x', new=bad)
        self.assertEqual(book.audit_rows(), [])

    def test_audit_survives_a_restart(self):
        self.book().audit('system', 'sign_in', 'github:subject-1', result='denied')
        rows = accounting.Accounting(self.db, clock=self.clock).audit_rows()
        self.assertEqual([(r.action, r.detail) for r in rows], [('sign_in', {'result': 'denied'})])

    def test_audit_ids_never_repeat(self):
        book = self.book()
        for _ in range(3):
            book.audit('system', 'admin_action', 'x')
        self.assertEqual([r.id for r in book.audit_rows()], [1, 2, 3])

    def test_audit_rows_can_be_limited_newest_first(self):
        book = self.book()
        for i in range(10):
            book.audit('system', 'admin_action', 'x', new='n%d' % i)
        newest = book.audit_rows(limit=3, newest_first=True)
        self.assertEqual([r.detail['new'] for r in newest], ['n9', 'n8', 'n7'])
        oldest = book.audit_rows(limit=3)
        self.assertEqual([r.detail['new'] for r in oldest], ['n0', 'n1', 'n2'])
        self.assertEqual(len(book.audit_rows()), 10)            # no limit: everything, as before
        book.audit('system', 'sign_in', 'x', result='ok')
        self.assertEqual([r.action for r in book.audit_rows('sign_in', limit=5,
                                                            newest_first=True)], ['sign_in'])

    def test_usage_totals_sum_per_key_without_reading_every_row(self):
        book = self.book()
        book.record_usage(self.key_id, 10.0, 1.0, 200)
        book.record_usage(self.key_id, 5.5, 1.0, 500)
        self.clock.now += DAY
        book.record_usage(self.key_id, 4.5, 1.0, 200)
        book.record_usage(self.key_id + 1, 1.0, 1.0, 200)
        self.assertEqual(book.usage_totals(), {self.key_id: (3, 20.0), self.key_id + 1: (1, 1.0)})
        self.assertEqual(accounting.Accounting(self.db, clock=self.clock).usage_totals()
                         [self.key_id], (3, 20.0))


# ---- through the HTTP endpoint ---------------------------------------------------------------

class UsageEndpointTest(AccountingCase):
    def test_a_request_is_recorded_for_its_key(self):
        client = self.client()
        self.assertEqual(post(client, self.key, audio=tiny_wav(2.0)).status_code, 200)
        self.assertEqual(post(client, self.key, audio=tiny_wav(1.0)).status_code, 200)
        row = self.book().usage_rows(self.key_id)[0]
        self.assertEqual((row.requests, row.errors), (2, 0))
        self.assertAlmostEqual(row.audio_s, 3.0, places=2)
        self.assertGreater(row.decode_s, 0.0)

    def test_failed_and_refused_requests_are_errors_with_no_audio(self):
        client = self.client(rate_limit_per_minute=3)
        self.assertEqual(post(client, self.key, data={'vad_filter': 'maybe'}).status_code, 422)
        self.assertEqual(post(client, self.key).status_code, 200)
        self.assertEqual(post(client, self.key).status_code, 200)
        self.assertEqual(post(client, self.key).status_code, 429)    # the bucket held 3
        row = self.book().usage_rows(self.key_id)[0]
        self.assertEqual((row.requests, row.errors), (4, 2))
        self.assertAlmostEqual(row.audio_s, 0.4, places=2)    # only the two decoded clips

    def test_an_unauthenticated_request_is_not_recorded(self):
        client = self.client()
        self.assertEqual(post(client, 'wn_' + 'B' * 43).status_code, 401)
        self.assertEqual(self.book().usage_rows(), [])

    def test_the_static_key_file_and_an_open_server_record_nothing(self):
        # No key id to book the usage under: nothing is written and nothing fails.
        file_key = os.path.join(self.tmp, 'static')
        with open(file_key, 'w', encoding='utf-8') as f:
            f.write('static-key-0123456789\n')
        client = self.client(key_file=file_key)
        self.assertEqual(post(client, 'static-key-0123456789').status_code, 200)
        self.assertEqual(self.book().usage_rows(), [])

    def test_usage_survives_a_gateway_restart(self):
        first = self.client()
        post(first, self.key)
        second = self.client()    # a fresh app on the same database, as after a restart
        post(second, self.key)
        row = self.book().usage_rows(self.key_id)[0]
        self.assertEqual(row.requests, 2)

    def test_a_separate_accounting_database_can_be_named(self):
        other = os.path.join(self.tmp, 'usage.db')
        client = self.client(accounting_db=other)
        post(client, self.key)
        self.assertEqual(accounting.Accounting(other, clock=self.clock).usage_rows(self.key_id)[0]
                         .requests, 1)
        self.assertEqual(self.book().usage_rows(), [])
        self.assertEqual(oct(os.stat(other).st_mode & 0o777), '0o600')

    def test_a_failing_write_does_not_fail_the_request(self):
        class Broken(accounting.Accounting):
            def record_usage(self, *args, **kwargs):
                raise sqlite3.OperationalError('database is locked ZZ-SENTINEL-7')
        logs = self.capture_logs()
        client = self.client(accounting_obj=Broken(self.db, clock=self.clock))
        self.assertEqual(post(client, self.key).status_code, 200)
        logged = logs.getvalue()
        self.assertIn('usage record failed', logged)
        self.assertIn('OperationalError', logged)
        self.assertNotIn('ZZ-SENTINEL-7', logged)    # the class name only, never the message


class SlowWriteTest(AccountingCase):
    """The write happens after the response: a slow database does not slow the request."""

    def serve(self, app):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning', lifespan='on'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(10)
            sock.close()
        self.addCleanup(stop)
        deadline = time.monotonic() + 10
        while not server.started:
            if time.monotonic() > deadline:
                self.fail('uvicorn did not start')
            time.sleep(0.02)
        return 'http://127.0.0.1:%d' % port

    def test_usage_recorded_after_response(self):
        written = threading.Event()

        class Slow(accounting.Accounting):
            def record_usage(self, *args, **kwargs):
                time.sleep(1.0)
                super().record_usage(*args, **kwargs)
                written.set()

        url = self.serve(self.app(accounting_obj=Slow(self.db, clock=self.clock)))
        import httpx
        with httpx.Client(base_url=url, timeout=30) as client:
            client.get('/health')    # warm the connection and the app
            started = time.monotonic()
            reply = client.post('/v1/audio/transcriptions', headers=bearer(self.key),
                                files={'file': ('a.wav', tiny_wav(), 'audio/wav')})
            elapsed = time.monotonic() - started
        self.assertEqual(reply.status_code, 200)
        self.assertLess(elapsed, 0.3, 'the response waited for the usage write')
        self.assertTrue(written.wait(WAIT), 'the usage record was never written')
        self.assertEqual(self.book().usage_rows(self.key_id)[0].requests, 1)


class PrivacyTest(AccountingCase):
    def test_sentinel_text_never_reaches_db_or_logs(self):
        logs = self.capture_logs()
        backend = backends.FakeBackend(text='ZZ-SENTINEL said this')
        client = self.client(backend)
        pp = {'replacements': ['ZZ-SENTINEL-3=>x']}
        files = {'file': ('ZZ-SENTINEL-6.wav', tiny_wav(), 'audio/wav'),
                 'post_processing': (None, json.dumps(pp), 'application/json')}
        data = {'prompt': 'ZZ-SENTINEL-2', 'hotwords': 'ZZ-SENTINEL-2'}
        reply = client.post('/v1/audio/transcriptions', data=data, files=files,
                            headers=bearer(self.key))
        self.assertEqual(reply.status_code, 200)
        self.assertIn('ZZ-SENTINEL', reply.text)    # control: the text did pass through
        # and a refused request that carries the same values
        refused = client.post('/v1/audio/transcriptions',
                              data=dict(data, vad_filter='ZZ-SENTINEL-5'), files=files,
                              headers=bearer(self.key))
        self.assertEqual(refused.status_code, 422)

        row = self.book().usage_rows(self.key_id)[0]
        self.assertEqual(row.requests, 2)    # control: the records were written
        logged = logs.getvalue()
        self.assertIn('transcribe', logged, 'control: the gateway logged nothing')
        with open(self.db, 'rb') as f:
            stored = f.read()
        self.assertIn(b'usage_daily', stored)    # control: this is the file that holds the rows
        for sentinel in ('ZZ-SENTINEL', 'ZZ-SENTINEL-2', 'ZZ-SENTINEL-3', 'ZZ-SENTINEL-5',
                         'ZZ-SENTINEL-6'):
            self.assertNotIn(sentinel, logged)
            self.assertNotIn(sentinel.encode(), stored)
        for secret in (self.key, self.key[3:]):
            self.assertNotIn(secret.encode(), stored)
            self.assertNotIn(secret, logged)

    def test_usage_rows_hold_numbers_only(self):
        post(self.client(), self.key)
        with sqlite3.connect(self.db) as db:
            for table in ('usage_daily',):
                for row in db.execute('SELECT * FROM %s' % table):
                    for value in row[2:]:
                        self.assertIsInstance(value, (int, float))


if __name__ == '__main__':
    unittest.main()
