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
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import json
import logging
import os
import shutil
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
                        'result', 'via', 'device', 'port', 'key_id'):    # via..key_id: #48
            book.audit('system', 'limit_changed', 'x', **{allowed: 'v'})
        self.assertEqual(len(book.audit_rows()), 12)

    def test_audit_action_must_be_known(self):
        book = self.book()
        for action in ('sign_in', 'key_issued', 'key_revoked', 'key_expired', 'limit_changed',
                       'admin_action', 'app_code_issued', 'app_code_reused'):
            book.audit('system', action, 'x')
        for action in ('delete_everything', '', 'SIGN_IN', None):
            with self.assertRaises(ValueError, msg=repr(action)):
                book.audit('system', action, 'x')
        self.assertEqual(len(book.audit_rows()), 8)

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
        # No key id to book a per-key row under: none is written and nothing fails (#46: the
        # request still counts in the server-wide totals).
        file_key = os.path.join(self.tmp, 'static')
        with open(file_key, 'w', encoding='utf-8') as f:
            f.write('static-key-0123456789\n')
        client = self.client(key_file=file_key)
        self.assertEqual(post(client, 'static-key-0123456789').status_code, 200)
        self.assertEqual(self.book().usage_rows(), [])
        self.assertEqual(self.book().window(1).successes, 1)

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
        # The usage write takes 1.0 s: a response that waited for it took at least that long. The
        # bound sits below it and far above a normal run, so a stall of the process (0.4 s at
        # most) cannot reach it; and the write itself cannot have finished yet.
        self.assertLess(elapsed, 0.9, 'the response waited for the usage write')
        self.assertFalse(written.is_set(), 'the response waited for the usage write')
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


# ---- #46: counters per key and server-wide ---------------------------------------------------

FAIL_COLUMNS = ('refused', 'limited', 'busy', 'upstream', 'invalid')


def server_rows(book):
    """The server-wide rows as {(day, model, device): Totals}."""
    return {(r.day, r.model, r.device): r.totals for r in book.server_rows()}


class CounterTest(AccountingCase):
    """Every counter of #46, one test each; requests == successes + the failure classes."""

    def one(self, **kw):
        book = self.book()
        book.record_usage(self.key_id, kw.pop('audio_s', 0.0), kw.pop('decode_s', 0.0),
                          kw.pop('status', 200), **kw)
        return book.usage_by_key(day_string(NOON))[self.key_id]

    def test_a_success(self):
        t = self.one(audio_s=2.0, decode_s=0.5, queue_s=0.25, tokens=7, outcome='ok',
                     model='m', device='cuda')
        self.assertEqual((t.requests, t.successes, t.failures), (1, 1, 0))
        self.assertEqual((t.audio_s, t.processing_s, t.queue_s, t.tokens), (2.0, 0.5, 0.25, 7))

    def test_each_failure_class_has_its_own_counter(self):
        for outcome, status in (('refused', 403), ('limited', 429), ('busy', 503),
                                ('upstream', 503), ('invalid', 422)):
            with self.subTest(outcome):
                book = accounting.Accounting(os.path.join(self.tmp, outcome + '.db'),
                                             clock=self.clock)
                book.record_usage(self.key_id, 0.0, 0.0, status, outcome=outcome)
                t = book.usage_by_key(day_string(NOON))[self.key_id]
                self.assertEqual((t.requests, t.successes, t.failures), (1, 0, 1))
                self.assertEqual(getattr(t, outcome), 1)
                self.assertEqual(sum(getattr(t, name) for name in FAIL_COLUMNS), 1)
                with sqlite3.connect(book.path) as db:       # the old `errors` stays the sum
                    self.assertEqual(db.execute('SELECT errors FROM usage_daily').fetchone()[0], 1)

    def test_the_classes_add_up_to_the_requests(self):
        book = self.book()
        for outcome, status in (('ok', 200), ('ok', 200), ('refused', 401), ('limited', 429),
                                ('busy', 503), ('upstream', 502), ('invalid', 400)):
            book.record_usage(self.key_id, 0.0, 0.0, status, outcome=outcome)
        t = book.totals_since(day_string(NOON))
        self.assertEqual(t.requests, 7)
        self.assertEqual(t.successes + sum(getattr(t, n) for n in FAIL_COLUMNS), t.requests)

    def test_without_an_outcome_the_status_decides(self):
        book = self.book()
        for status in (200, 401, 403, 429, 503, 500, 502, 400, 413, 422):
            book.record_usage(self.key_id, 0.0, 0.0, status)
        t = book.totals_since(day_string(NOON))
        self.assertEqual((t.successes, t.refused, t.limited, t.busy, t.upstream, t.invalid),
                         (1, 2, 1, 1, 2, 3))

    def test_an_unauthenticated_request_is_a_server_wide_row_only(self):
        book = self.book()
        book.record_usage(None, 0.0, 0.0, 401, outcome='refused')
        self.assertEqual(book.usage_rows(), [])
        self.assertEqual(book.totals_since(day_string(NOON)).refused, 1)

    def test_server_rows_are_split_by_model_and_device(self):
        book = self.book()
        book.record_usage(self.key_id, 1.0, 0.5, 200, outcome='ok', model='turbo', device='cuda')
        book.record_usage(self.key_id, 1.0, 0.5, 200, outcome='ok', model='turbo', device='cuda')
        book.record_usage(self.key_id, 1.0, 0.5, 200, outcome='ok', model='small', device='cpu')
        book.record_usage(self.key_id, 0.0, 0.0, 429, outcome='limited')
        rows = server_rows(book)
        day = day_string(NOON)
        self.assertEqual(rows[(day, 'turbo', 'cuda')].requests, 2)
        self.assertEqual(rows[(day, 'small', 'cpu')].requests, 1)
        self.assertEqual(rows[(day, '', '')].limited, 1)
        self.assertEqual(book.totals_since(day).requests, 4)
        listed = {(m, d): t.requests for m, d, t in book.by_model_device(day)}
        self.assertEqual(listed, {('turbo', 'cuda'): 2, ('small', 'cpu'): 1, ('', ''): 1})

    def test_a_model_or_device_that_is_not_a_plain_label_is_other(self):
        book = self.book()
        for bad in ('has space', 'x' * 101, 'new\nline', 'ZZ=>text', '<b>', 5):
            self.assertEqual(accounting.clean_label(bad), 'other', repr(bad))
        for good in ('Systran/faster-whisper-tiny', 'whisper-turbo-zhtw-r32', 'cuda', 'a_b.c:d@1'):
            self.assertEqual(accounting.clean_label(good), good)
        self.assertEqual(accounting.clean_label(None), '')
        book.record_usage(self.key_id, 0.0, 0.1, 200, outcome='ok', model='ZZ text', device='cuda')
        self.assertIn(('other', 'cuda'), {(m, d) for m, d, _t in book.by_model_device(
            day_string(NOON))})

    def test_garbage_is_refused_not_stored(self):
        book = self.book()
        for kw in ({'outcome': 'maybe'}, {'queue_s': -1.0}, {'queue_s': float('nan')},
                   {'tokens': -1}, {'tokens': 1.5}, {'tokens': True}):
            with self.assertRaises(ValueError, msg=repr(kw)):
                book.record_usage(self.key_id, 0.0, 0.0, 200, **kw)
        self.assertEqual(book.usage_rows(), [])
        self.assertEqual(book.server_rows(), [])


class WindowTest(AccountingCase):
    def test_today_7_days_and_30_days(self):
        book = self.book()
        for ago in (0, 0, 3, 6, 7, 29, 30, 45):
            self.clock.now = NOON - ago * DAY
            book.record_usage(self.key_id, 1.0, 0.5, 200, outcome='ok')
        self.clock.now = NOON
        self.assertEqual([book.totals_since(day_string(NOON - (n - 1) * DAY)).requests
                          for n in (1, 7, 30)], [2, 4, 6])
        self.assertEqual([book.window(n).requests for n in (1, 7, 30)], [2, 4, 6])
        self.assertEqual(book.window(30).audio_s, 6.0)      # the 30 and 45 days ago are out

    def test_daily_totals_fill_the_days_nothing_happened(self):
        book = self.book()
        self.clock.now = NOON - 2 * DAY
        book.record_usage(self.key_id, 1.0, 0.5, 200, outcome='ok')
        self.clock.now = NOON
        book.record_usage(self.key_id, 1.0, 0.5, 500, outcome='upstream')
        days = book.daily_totals(4)
        self.assertEqual([d for d, _t in days],
                         [day_string(NOON - n * DAY) for n in (3, 2, 1, 0)])
        self.assertEqual([t.requests for _d, t in days], [0, 1, 0, 1])
        self.assertEqual([t.successes for _d, t in days], [0, 1, 0, 0])

    def test_usage_by_key_sums_a_window_and_can_be_limited_to_some_keys(self):
        book = self.book()
        book.record_usage(self.key_id, 2.0, 1.0, 200, outcome='ok', tokens=10)
        book.record_usage(self.key_id + 1, 3.0, 2.0, 200, outcome='ok', tokens=20)
        self.clock.now = NOON - 40 * DAY
        book.record_usage(self.key_id, 100.0, 100.0, 200, outcome='ok')
        self.clock.now = NOON
        since = day_string(NOON - 29 * DAY)
        everyone = book.usage_by_key(since)
        self.assertEqual({k: (t.requests, t.audio_s, t.processing_s, t.tokens)
                          for k, t in everyone.items()},
                         {self.key_id: (1, 2.0, 1.0, 10), self.key_id + 1: (1, 3.0, 2.0, 20)})
        self.assertEqual(list(book.usage_by_key(since, [self.key_id + 1])), [self.key_id + 1])
        self.assertEqual(book.usage_by_key(since, []), {})
        self.assertEqual(book.usage_for(since, [self.key_id, self.key_id + 1]).tokens, 30)
        self.assertEqual(book.usage_for(since, []).requests, 0)


class MigrationTest(AccountingCase):
    """A usage table made by the version before #46 gains the new columns, keeps its rows, and
    seeds the server-wide history from them."""

    OLD = """CREATE TABLE usage_daily (key_id INTEGER NOT NULL, day TEXT NOT NULL,
             requests INTEGER NOT NULL DEFAULT 0, audio_s REAL NOT NULL DEFAULT 0,
             decode_s REAL NOT NULL DEFAULT 0, errors INTEGER NOT NULL DEFAULT 0,
             PRIMARY KEY (key_id, day))"""

    def old_database(self):
        path = os.path.join(self.tmp, 'old.db')
        with sqlite3.connect(path) as db:
            db.execute(self.OLD)
            db.executemany('INSERT INTO usage_daily VALUES (?, ?, ?, ?, ?, ?)', [
                (1, day_string(NOON), 5, 50.0, 10.0, 2), (2, day_string(NOON), 1, 1.0, 1.0, 0),
                (1, day_string(NOON - DAY), 3, 30.0, 6.0, 0)])
        return path

    def test_old_rows_are_kept_and_successes_are_backfilled(self):
        book = accounting.Accounting(self.old_database(), clock=self.clock)
        mine = {(r.key_id, r.day): r for r in book.usage_rows()}
        self.assertEqual(mine[(1, day_string(NOON))].requests, 5)
        t = book.usage_by_key(day_string(NOON - DAY))[1]
        self.assertEqual((t.requests, t.successes, t.failures), (8, 6, 2))
        self.assertEqual((t.audio_s, t.processing_s, t.queue_s, t.tokens), (80.0, 16.0, 0.0, 0))

    def test_the_server_wide_history_is_seeded_once(self):
        path = self.old_database()
        for _ in range(2):          # a second open (another process, a restart) adds nothing
            book = accounting.Accounting(path, clock=self.clock)
        rows = server_rows(book)
        self.assertEqual(rows[(day_string(NOON), '', '')].requests, 6)
        self.assertEqual(rows[(day_string(NOON - DAY), '', '')].requests, 3)
        self.assertEqual(book.window(30).requests, 9)

    def test_new_requests_add_to_the_migrated_rows(self):
        book = accounting.Accounting(self.old_database(), clock=self.clock)
        book.record_usage(1, 1.0, 1.0, 200, outcome='ok', tokens=3)
        self.assertEqual(book.usage_by_key(day_string(NOON))[1].requests, 6)

    def test_two_openers_at_once_leave_one_consistent_schema(self):
        # A fresh old-format file each round: the race (switching to WAL and migrating at the
        # same moment) failed about 1 opener in 70 before connect() retried 'database is
        # locked', so one round proved nothing; 40 rounds of 6 openers fail reliably without it.
        source = self.old_database()
        for round_number in range(40):
            path = os.path.join(self.tmp, 'race-%d.db' % round_number)
            shutil.copyfile(source, path)
            errors = []

            def open_it():
                try:
                    accounting.Accounting(path, clock=self.clock)
                except Exception as err:     # noqa: BLE001
                    errors.append(err)
            threads = [threading.Thread(target=open_it) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(WAIT)
            self.assertEqual(errors, [], 'round %d' % round_number)
            book = accounting.Accounting(path, clock=self.clock)
            self.assertEqual(book.window(30).requests, 9, 'round %d' % round_number)  # once

    def test_a_fresh_database_has_the_same_columns_as_a_migrated_one(self):
        fresh = accounting.Accounting(os.path.join(self.tmp, 'fresh.db'), clock=self.clock)
        migrated = accounting.Accounting(self.old_database(), clock=self.clock)

        def columns(book):
            with sqlite3.connect(book.path) as db:
                return {r[1] for r in db.execute('PRAGMA table_info(usage_daily)')}
        self.assertEqual(columns(fresh), columns(migrated))


class AuditActionMigrationTest(AccountingCase):
    """#48 added audit actions. The `audit` table's CHECK lists the actions, and SQLite cannot
    alter a CHECK, so a table made before it is rebuilt on open: rows and ids are kept, and the
    new actions are accepted afterwards."""

    OLD = """CREATE TABLE audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, actor TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN ('sign_in', 'key_issued', 'key_revoked',
            'key_expired', 'limit_changed', 'admin_action')),
        target TEXT NOT NULL, detail_json TEXT NOT NULL)"""

    def old_database(self, rows=3):
        path = os.path.join(self.tmp, 'old-audit.db')
        with sqlite3.connect(path) as db:
            db.execute(self.OLD)
            db.executemany('INSERT INTO audit (ts, actor, action, target, detail_json) '
                           'VALUES (?, ?, ?, ?, ?)',
                           [(NOON + n, 'entra:alice', 'sign_in', 'entra', '{"result": "ok"}')
                            for n in range(rows)])
            db.execute("DELETE FROM audit WHERE id = 2")         # a gap: ids must stay as they were
        return path

    def test_an_old_audit_table_keeps_its_rows_and_accepts_the_new_actions(self):
        book = accounting.Accounting(self.old_database(), clock=self.clock)
        self.assertEqual([(r.id, r.ts, r.actor, r.detail) for r in book.audit_rows()],
                         [(1, NOON, 'entra:alice', {'result': 'ok'}),
                          (3, NOON + 2, 'entra:alice', {'result': 'ok'})])
        for action in ('app_code_issued', 'app_code_reused'):
            book.audit('entra:alice', action, 'x', device='DESKTOP-01', port=49152)
        self.assertEqual([r.id for r in book.audit_rows()], [1, 3, 4, 5])    # numbering goes on

    def test_the_rebuilt_table_is_the_table_a_fresh_database_gets(self):
        migrated = accounting.Accounting(self.old_database(), clock=self.clock)
        fresh = accounting.Accounting(os.path.join(self.tmp, 'fresh-audit.db'), clock=self.clock)

        def shape(book):
            with sqlite3.connect(book.path) as db:
                return (db.execute("SELECT sql FROM sqlite_master WHERE name = 'audit'").fetchone(),
                        db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'audit%' "
                                   "ORDER BY name").fetchall())
        self.assertEqual(shape(migrated), shape(fresh))
        self.assertEqual(shape(fresh)[1], [('audit',)])           # no `audit_old` left behind

    def test_a_current_table_is_not_rebuilt_again(self):
        path = self.old_database()
        accounting.Accounting(path, clock=self.clock)
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE audit_marker (x)')
            db.execute("INSERT INTO audit (ts, actor, action, target, detail_json) "
                       "VALUES (1, 'a', 'app_code_issued', 't', '{}')")
        accounting.Accounting(path, clock=self.clock)             # a rebuild would drop that row
        self.assertEqual(len(accounting.Accounting(path, clock=self.clock).audit_rows()), 3)

    def test_two_openers_at_once_rebuild_it_once_and_lose_nothing(self):
        source = self.old_database(rows=30)
        for round_number in range(20):
            path = os.path.join(self.tmp, 'audit-race-%d.db' % round_number)
            shutil.copyfile(source, path)
            errors = []

            def open_it():
                try:
                    accounting.Accounting(path, clock=self.clock)
                except Exception as err:     # noqa: BLE001
                    errors.append(err)
            threads = [threading.Thread(target=open_it) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(WAIT)
            self.assertEqual(errors, [], 'round %d' % round_number)
            rows = accounting.Accounting(path, clock=self.clock).audit_rows()
            self.assertEqual(len(rows), 29, 'round %d' % round_number)
            with sqlite3.connect(path) as db:
                tables = [r[0] for r in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'audit%'")]
            self.assertEqual(tables, ['audit'], 'round %d' % round_number)


class TokenEstimateTest(unittest.TestCase):
    """The gateway sees no tokens (the backend answers plain text), so output tokens are an
    estimate from the text, using what the model's own tokenizer measured on this project's
    text on 2026-12-11: about 1.12 tokens per Han character and 4.7 letters per token of
    English."""

    @unittest.skipIf(MISSING, MISSING)
    def test_estimates(self):
        est = accounting.estimate_tokens
        self.assertEqual(est(''), 0)
        self.assertEqual(est('   '), 0)
        self.assertEqual(est(None), 0)
        self.assertEqual(est('你' * 100), 112)
        self.assertEqual(est('a' * 47), 10)
        self.assertGreaterEqual(est('a'), 1)          # any text is at least one token
        mixed = est('你好 hello world')
        self.assertTrue(3 <= mixed <= 8, mixed)

    @unittest.skipIf(MISSING, MISSING)
    def test_the_estimate_is_linear_in_length(self):
        est = accounting.estimate_tokens
        self.assertLessEqual(abs(est('你好' * 1000) - 10 * est('你好' * 100)), 10)


@unittest.skipIf(MISSING, MISSING)
class CounterEndpointTest(AccountingCase):
    """The counters, end to end through the gateway: what each kind of request books."""

    def totals(self):
        return self.book().window(1)

    def test_a_decoded_request_books_everything(self):
        client = self.client(backend_device='cuda', default_model='fake-whisper')
        reply = post(client, self.key, audio=tiny_wav(2.0))
        self.assertEqual(reply.status_code, 200)
        mine = self.book().usage_by_key(day_string(NOON))[self.key_id]
        self.assertEqual((mine.requests, mine.successes, mine.failures), (1, 1, 0))
        self.assertAlmostEqual(mine.audio_s, 2.0, places=2)
        self.assertGreater(mine.processing_s, 0.0)
        self.assertGreaterEqual(mine.queue_s, 0.0)
        self.assertGreater(mine.tokens, 0)
        rows = server_rows(self.book())
        self.assertEqual(list(rows), [(day_string(NOON), 'fake-whisper', 'cuda')])
        self.assertEqual(rows[(day_string(NOON), 'fake-whisper', 'cuda')].successes, 1)

    def test_a_request_that_names_a_model_is_booked_under_it(self):
        client = self.client(backend_device='cpu')
        post(client, self.key, data={'model': 'fake-whisper'})
        self.assertEqual([(m, d) for m, d, _t in self.book().by_model_device(
            day_string(NOON))], [('fake-whisper', 'cpu')])

    def test_whisper_1_is_booked_under_the_default_model_it_means(self):      # #109
        client = self.client(backend_device='cpu', default_model='fake-whisper')
        self.assertEqual(post(client, self.key, data={'model': 'whisper-1'}).status_code, 200)
        self.assertEqual([(m, d) for m, d, _t in self.book().by_model_device(
            day_string(NOON))], [('fake-whisper', 'cpu')])

    def test_a_model_the_server_does_not_serve_books_as_invalid(self):         # #109
        client = self.client(default_model='fake-whisper')
        self.assertEqual(post(client, self.key, data={'model': 'nope'}).status_code, 422)
        t = self.totals()
        self.assertEqual((t.requests, t.successes, t.invalid), (1, 0, 1))

    def test_the_device_defaults_to_unknown(self):
        client = self.client()
        post(client, self.key)
        self.assertEqual([d for _m, d, _t in self.book().by_model_device(
            day_string(NOON))], ['unknown'])

    def test_a_bad_key_is_refused_and_counted_server_wide(self):
        client = self.client()
        self.assertEqual(post(client, 'wn_' + 'B' * 43).status_code, 401)
        self.assertEqual((self.totals().requests, self.totals().refused), (1, 1))
        self.assertEqual(self.book().usage_rows(), [])

    def test_a_model_the_key_may_not_use_is_refused(self):
        restricted = self.store.issue(OWNER, 'limited', allowed_models=['other-model'])
        client = self.client()
        self.assertEqual(post(client, restricted, data={'model': 'fake-whisper'}).status_code, 403)
        self.assertEqual(self.totals().refused, 1)

    def test_over_the_rate_limit_is_limited(self):
        client = self.client(rate_limit_per_minute=1)
        post(client, self.key)
        self.assertEqual(post(client, self.key).status_code, 429)
        t = self.totals()
        self.assertEqual((t.requests, t.successes, t.limited), (2, 1, 1))

    def test_over_the_daily_quota_is_limited(self):
        client = self.client(daily_audio_seconds=3)
        self.assertEqual(post(client, self.key, audio=tiny_wav(2.0)).status_code, 200)
        self.assertEqual(post(client, self.key, audio=tiny_wav(2.0)).status_code, 429)
        self.assertEqual(self.totals().limited, 1)

    def test_a_full_queue_is_busy_and_books_no_decode_time(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=0)
        outcome = {}
        first = threading.Thread(target=lambda: outcome.__setitem__('first', post(client, self.key)),
                                 daemon=True)
        first.start()
        self.assertTrue(started.wait(WAIT))
        self.assertEqual(post(client, self.key).status_code, 503)
        gate.set()
        first.join(WAIT)
        t = self.totals()
        self.assertEqual((t.requests, t.successes, t.busy, t.upstream), (2, 1, 1, 0))

    def test_a_backend_failure_is_upstream(self):
        class Down(backends.FakeBackend):
            async def transcribe(self, audio, filename, fields):
                raise backends.BackendError('unavailable')
        client = self.client(Down())
        self.assertEqual(post(client, self.key).status_code, 503)
        t = self.totals()
        self.assertEqual((t.upstream, t.busy), (1, 0))
        self.assertEqual([m for m, _d, _t in self.book().by_model_device(day_string(NOON))], [''])

    def test_a_malformed_request_is_invalid(self):
        client = self.client()
        self.assertEqual(post(client, self.key, data={'vad_filter': 'maybe'}).status_code, 422)
        self.assertEqual(self.totals().invalid, 1)

    def test_queue_wait_is_booked(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=2)
        outcome = {}
        first = threading.Thread(target=lambda: outcome.__setitem__('first', post(client, self.key)),
                                 daemon=True)
        first.start()
        self.assertTrue(started.wait(WAIT))
        second = threading.Thread(target=lambda: outcome.__setitem__('second',
                                                                      post(client, self.key)),
                                  daemon=True)
        second.start()
        time.sleep(0.4)
        gate.set()
        first.join(WAIT)
        second.join(WAIT)
        self.assertGreaterEqual(self.totals().queue_s, 0.3)

    def test_the_counters_hold_numbers_and_labels_only(self):
        backend = backends.FakeBackend(text='ZZ-SENTINEL said this')
        client = self.client(backend, backend_device='cuda')
        post(client, self.key, data={'prompt': 'ZZ-SENTINEL-2', 'model': 'fake-whisper'})
        with sqlite3.connect(self.db) as db:
            for row in db.execute('SELECT * FROM usage_daily'):
                for value in row:
                    self.assertIsInstance(value, (int, float, str))
            for row in db.execute('SELECT day, model, device FROM usage_server_daily'):
                self.assertEqual(row[1:], ('fake-whisper', 'cuda'))
            for row in db.execute('SELECT * FROM usage_server_daily'):
                for value in row[3:]:
                    self.assertIsInstance(value, (int, float))
        with open(self.db, 'rb') as f:
            self.assertNotIn(b'ZZ-SENTINEL', f.read())


if __name__ == '__main__':
    unittest.main()
