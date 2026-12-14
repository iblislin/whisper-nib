# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app's sign-in client against the REAL account service and gateway, end to end (#48 X1;
docs/superpowers/specs/2026-12-11-app-sign-in-design.md, 〈端到端流程〉).

Nothing in the chain is a stand-in except the identity provider (tests/accounts_fake_idp.py), the
fake transcription backend and the credential store:

    app_sign_in.sign_in_url  ->  a browser (an httpx client) follows /app/authorize, signs in at the
    fake IdP, reads the consent page and POSTs Allow with its CSRF token  ->  the 303 reaches the
    app's REAL loopback Listener on 127.0.0.1  ->  app_sign_in.finish redeems the code at
    /app/token  ->  the key is in the (fake) credential store  ->  the gateway, over the same
    keys.db, answers GET /v1/models with it  ->  app_sign_in.sign_out(revoke_on_server=True)  ->
    the gateway answers 401 once its 30 s lookup cache has expired (the injected clock).

The second test runs the same flow with every secret a sentinel (secrets.token_urlsafe patched) and
asserts that none of them is in the logs, the listener's stderr, the audit table, the app's own
files or any response other than the one that must carry it.

The app's modules import PySide6 only for translate(); where it is not installed (the gateway's
own venv, which has the server's dependencies and not the app's) a stand-in with the same
behaviour as an untranslated interface is put in its place, so the test runs in both.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_app_sign_in_e2e -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import datetime
import io
import logging
import os
import secrets
import sys
import threading
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    import PySide6  # noqa: F401
except ImportError:
    _i18n = types.ModuleType('whisperwriter.i18n')
    _i18n.translate = lambda context, text, disambiguation=None, n=-1: text
    _i18n.QT_TRANSLATE_NOOP = lambda context, text: text
    _i18n.current_language = lambda: 'en'
    sys.modules['whisperwriter.i18n'] = _i18n

from tests import test_accounts as base  # noqa: E402  (skips itself when the dependencies are missing)
from tests import test_accounts_app_sign_in as signin  # noqa: E402

MISSING = base.MISSING
if not MISSING:
    import httpx
    from fastapi.testclient import TestClient

    from gateway import app as gateway_app
    from gateway import backends
    from gateway import config as gateway_config
    from whisperwriter import app_sign_in, credentials, server_version

API = base.PUBLIC + '/v1'               # same origin as the account service (decision 1)
DEVICE = 'DESKTOP-01'


class StoreBackend:
    """The credential store: what keyring.get_keyring() returns, in memory."""
    priority = 5

    def __init__(self):
        self.data = {}

    def get_password(self, service, user):
        return self.data.get((service, user))

    def set_password(self, service, user, value):
        self.data[(service, user)] = value

    def delete_password(self, service, user):
        self.data.pop((service, user), None)


@unittest.skipIf(MISSING, MISSING)
class EndToEnd(signin.AppCase):
    def setUp(self):
        super().setUp()
        # the credential store and the app's own files live in the test's folder
        self.store_backend = StoreBackend()
        stub = types.ModuleType('keyring')
        stub.get_keyring = lambda: self.store_backend
        # only the one key is swapped and put back: mock.patch.dict(sys.modules) would also drop
        # every module imported meanwhile, and the next import would make a second httpx
        had_keyring = 'keyring' in sys.modules
        previous = sys.modules.get('keyring')
        sys.modules['keyring'] = stub
        self.addCleanup(lambda: sys.modules.__setitem__('keyring', previous) if had_keyring
                        else sys.modules.pop('keyring', None))
        patches = [mock.patch.object(credentials, 'file_path',
                                     lambda: os.path.join(self.tmp, 'credentials.json')),
                   mock.patch.object(app_sign_in, 'metadata_path',
                                     lambda: os.path.join(self.tmp, 'api-accounts.json')),
                   mock.patch.object(app_sign_in.socket, 'gethostname', lambda: DEVICE)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        credentials.reset()
        self.addCleanup(credentials.reset)
        server_version.reset()
        self.addCleanup(server_version.reset)
        # the gateway: the real app over the same keys.db, a fake transcription backend
        gateway = TestClient(gateway_app.create_app(
            gateway_config.Settings(_env_file=None, backend='fake', key_db=self.db,
                                    key_file=os.path.join(self.tmp, 'absent'),
                                    accounts_url=base.PUBLIC),
            backends.FakeBackend(), clock=self.clock))
        gateway.__enter__()
        self.addCleanup(gateway.__exit__, None, None, None)
        self.gateway = gateway
        # what the app learned from /health of that gateway, not a hand-written dictionary
        health = gateway.get('/health')
        self.assertEqual(health.status_code, 200)
        server_version.record(API, health.json())
        self.app_http = self.browser()          # the app's own client: no cookie of the browser
        self.listener_httpx = httpx.Client(trust_env=False, timeout=10)
        self.addCleanup(self.listener_httpx.close)

    # ---- the steps -------------------------------------------------------------------------

    def start_finish(self, attempt):
        """finish() on a worker thread (it blocks until the browser's redirect arrives)."""
        box = {}

        def run():
            try:
                box['account'] = app_sign_in.finish(attempt, http=self.app_http)
            except BaseException as error:        # reported by join()
                box['error'] = error

        thread = threading.Thread(target=run, name='e2e-finish', daemon=True)
        thread.start()
        return thread, box

    def browse(self, attempt):
        """The user's side: open the authorize URL, sign in at the IdP, press Allow, and let the
        browser follow the redirect to the app's listener. Returns the listener's response."""
        browser = self.browser()
        response = browser.get(attempt.url)
        self.assertEqual(response.status_code, 200, response.text)        # the provider choice
        done = self.callback('entra', 'alice', browser)
        self.assertEqual((done.status_code, done.headers['location']), (303, '/app/consent'))
        consent = browser.get('/app/consent')
        self.assertEqual(consent.status_code, 200)
        self.assertIn(DEVICE, consent.text)
        allowed = browser.post('/app/authorize/confirm', data={
            'csrf': base.csrf_of(consent.text), 'txn': signin.txn_of(consent.text),
            'decision': 'allow'})
        self.assertEqual(allowed.status_code, 303, allowed.text)
        location = allowed.headers['location']
        self.assertTrue(location.startswith('http://127.0.0.1:'), location)
        return self.listener_httpx.get(location)

    def sign_in(self):
        attempt = app_sign_in.sign_in_url(API)
        thread, box = self.start_finish(attempt)
        landed = self.browse(attempt)
        thread.join(15)
        self.assertFalse(thread.is_alive(), 'finish() did not return')
        self.assertNotIn('error', box, repr(box.get('error')))
        return attempt, landed, box['account']

    def models(self, key):
        return self.gateway.get('/v1/models', headers={'Authorization': 'Bearer ' + key})

    # ---- the tests -------------------------------------------------------------------------

    def test_sign_in_use_the_key_sign_out_and_the_gateway_refuses_it(self):
        attempt, landed, account = self.sign_in()
        self.assertEqual(landed.status_code, 200)                  # the browser's "you can close it"
        # the key is in the credential store, under this server's origin, and nowhere else
        key = credentials.get(API)
        self.assertRegex(key, r'^wn_[A-Za-z0-9_-]{43}$')
        self.assertEqual(list(self.store_backend.data.values()), [key])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'credentials.json')))
        with open(app_sign_in.metadata_path(), encoding='utf-8') as handle:
            self.assertNotIn(key, handle.read())
        # what the app remembers is what the service issued, and the gateway knows the same key
        record = self.store.lookup(key)
        self.assertEqual((account.key_id, account.prefix, account.via, account.device_name),
                         (record.id, record.display_prefix, 'app', DEVICE))
        self.assertEqual(account.expires, datetime.datetime.fromtimestamp(
            record.expires, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))
        self.assertEqual(record.name, 'WhisperNib – ' + DEVICE)
        self.assertEqual(self.models(key).status_code, 200)
        # the listener is closed once the redirect has been handled
        with self.assertRaises(httpx.TransportError):
            self.listener_httpx.get(attempt.listener.redirect_uri + '?code=x&state=y')
        # signing out revokes it at the service and removes the local copy
        result = app_sign_in.sign_out(API, revoke_on_server=True, http=self.app_http)
        self.assertEqual((result.attempted, result.revoked), (True, True))
        self.assertIsNone(credentials.get(API))
        self.assertEqual(self.store_backend.data, {})
        self.assertIsNone(app_sign_in.account(API))
        self.assertIsNone(self.store.lookup(key))                  # revoked in keys.db
        # the gateway's lookup cache still holds the record for 30 s ...
        self.assertEqual(self.models(key).status_code, 200)
        # ... and refuses the key after that
        self.clock.now += 31
        self.assertEqual(self.models(key).status_code, 401)

    def test_signing_in_again_replaces_the_key_and_revokes_the_old_one(self):
        self.sign_in()
        first = credentials.get(API)
        self.assertEqual(self.models(first).status_code, 200)
        self.sign_in()
        second = credentials.get(API)
        self.assertNotEqual(first, second)
        self.assertIsNone(self.store.lookup(first))                # decision 3
        self.assertIsNotNone(self.store.lookup(second))
        self.clock.now += 31
        self.assertEqual(self.models(first).status_code, 401)
        self.assertEqual(self.models(second).status_code, 200)

    def test_no_secret_of_the_whole_flow_is_in_a_log_stderr_the_audit_table_or_a_file(self):
        handed = []

        def sentinel(nbytes=32):
            value = ('SENTINEL%03d' % len(handed)).ljust(43, 'X')[:43]
            handed.append(value)
            return value

        httpx_log = logging.getLogger('httpx')          # the simulated clients log request lines
        self.addCleanup(httpx_log.setLevel, httpx_log.level)
        httpx_log.setLevel(logging.WARNING)
        stderr = io.StringIO()
        with mock.patch.object(secrets, 'token_urlsafe', side_effect=sentinel), \
                base.captured_logs() as log_stream, contextlib.redirect_stderr(stderr), \
                contextlib.redirect_stdout(stderr):
            attempt, _landed, account = self.sign_in()
            key = credentials.get(API)
            self.assertEqual(self.models(key).status_code, 200)
            app_sign_in.sign_out(API, revoke_on_server=True, http=self.app_http)
        self.assertTrue(handed and len(set(handed)) == len(handed))
        secret_key = key[3:]
        self.assertIn(secret_key, handed)                           # the control: the key was one
        self.assertIn(attempt.state, handed)
        self.assertIn(attempt.verifier, handed)
        text = log_stream.getvalue() + stderr.getvalue() + repr(self.accounting.audit_rows())
        for name in ('api-accounts.json', 'credentials.json'):
            path = os.path.join(self.tmp, name)
            if os.path.exists(path):
                with open(path, encoding='utf-8') as handle:
                    text += handle.read()
        for value in handed:
            self.assertNotIn(value, text, 'a secret reached a log, stderr, the audit table or a file')
        self.assertTrue(text.strip(), 'the captured text is empty: the capture did not run')


if __name__ == '__main__':
    unittest.main()
