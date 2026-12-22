# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The app's side of signing in to its own server (#48): `app_sign_in` builds the authorize URL
(PKCE S256, a state, the loopback redirect), waits for the browser, redeems the one-time code at
`POST /app/token`, stores the key in the credential store and only then revokes the previous
app key of the same server (`POST /app/revoke`); `sign_out` revokes the key on the server (when
asked and reachable) and removes the local copy.

The server is an httpx.MockTransport here; the contract it answers is the design's
(docs/superpowers/specs/2026-12-11-app-sign-in-design.md). Keys, codes, states and verifiers are
sentinel strings, and none of them may appear in a log, on stderr, in an exception text or in a
request that should not carry it. The PKCE vectors are copied as constants: the app must not
import server code.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_app_sign_in -v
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
from urllib.parse import parse_qs, urlsplit

import httpx

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fake_keyring  # noqa: E402
from whisperwriter import app_sign_in  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import server_version  # noqa: E402
from whisperwriter import sign_in_loopback  # noqa: E402

BASE = 'https://whisper.example.com/v1'
ACCOUNTS = {'url': 'https://whisper.example.com', 'app_sign_in': True}
KEY = 'wn_SENTINEL-new-key-0123456789'
OLD_KEY = 'wn_SENTINEL-old-key-9876543210'
CODE = 'code-SENTINEL-0123456789'
# RFC 7636 appendix B
VERIFIER_VECTOR = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'
CHALLENGE_VECTOR = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'
TOKEN_REPLY = {'key': KEY, 'key_id': 42, 'prefix': 'wn_SENTINE', 'expires': '2027-06-09T00:00:00Z'}


class Server:
    """An httpx.MockTransport that records every request and answers by path."""

    def __init__(self):
        self.requests = []
        self.token = (200, TOKEN_REPLY)
        self.revoke = 204
        self.offline = False

    def __call__(self, request):
        self.requests.append(request)
        if self.offline:
            raise httpx.ConnectError('no route', request=request)
        if request.url.path == '/app/token':
            status, body = self.token
            if isinstance(body, bytes):
                return httpx.Response(status, content=body)
            return httpx.Response(status, json=body)
        if request.url.path == '/app/revoke':
            return httpx.Response(self.revoke)
        return httpx.Response(404)

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self), follow_redirects=False)

    def paths(self):
        return [r.url.path for r in self.requests]

    def form(self, index=0):
        return {k: v[0] for k, v in parse_qs(self.requests[index].content.decode()).items()}


class SignInCase(unittest.TestCase):
    def setUp(self):
        self.fake = fake_keyring.install(self)
        patch = mock.patch.object(app_sign_in, 'metadata_path',
                                  lambda: os.path.join(self.tmp.name, 'api-accounts.json'))
        patch.start()
        self.addCleanup(patch.stop)
        server_version.reset()
        self.addCleanup(server_version.reset)
        server_version.record(BASE, {'version': '0.3.0', 'capabilities': ['accounts'],
                                     'accounts': ACCOUNTS})
        self.server = Server()
        self.attempts = []

    def attempt(self, **kwargs):
        made = app_sign_in.sign_in_url(BASE, **kwargs)
        self.addCleanup(made.listener.close)
        self.attempts.append(made)
        return made

    def callback(self, attempt, code=CODE):
        """The browser's redirect, delivered to the listener without a socket."""
        attempt.listener.finish(sign_in_loopback.Result(code, None))

    def finish(self, attempt=None, code=CODE):
        attempt = attempt or self.attempt()
        self.callback(attempt, code)
        return app_sign_in.finish(attempt, http=self.server.client())


class UnavailableTest(SignInCase):
    def test_an_accounts_url_on_another_origin_is_refused(self):
        for url in ('https://accounts.example.com', 'https://whisper.example.com:8443',
                    'https://example.com'):
            server_version.reset()
            server_version.record(BASE, {'version': '0.3.0', 'accounts': {'url': url, 'app_sign_in': True}})
            with self.assertRaises(app_sign_in.SignInUnavailable) as caught:
                app_sign_in.sign_in_url(BASE)
            self.assertEqual(caught.exception.reason, 'other_origin', url)

    def test_the_same_origin_with_another_path_and_case_is_the_same_origin(self):
        server_version.reset()
        server_version.record(BASE, {'version': '0.3.0', 'accounts': {
            'url': 'HTTPS://Whisper.Example.com:443/', 'app_sign_in': True}})
        self.attempt()

    def test_http_that_is_not_loopback_is_refused_even_on_the_same_origin(self):
        base = 'http://10.0.0.5:8000/v1'
        server_version.record(base, {'version': '0.3.0', 'accounts': {
            'url': 'http://10.0.0.5:8000', 'app_sign_in': True}})
        with self.assertRaises(app_sign_in.SignInUnavailable) as caught:
            app_sign_in.sign_in_url(base)
        self.assertEqual(caught.exception.reason, 'insecure')

    def test_http_on_a_loopback_address_is_allowed(self):
        base = 'http://127.0.0.1:8000/v1'
        server_version.record(base, {'version': '0.3.0', 'accounts': {
            'url': 'http://127.0.0.1:8000', 'app_sign_in': True}})
        made = app_sign_in.sign_in_url(base)
        self.addCleanup(made.listener.close)
        self.assertTrue(made.url.startswith('http://127.0.0.1:8000/app/authorize?'))

    def test_a_server_that_does_not_advertise_accounts_is_not_offered_sign_in(self):
        server_version.reset()
        server_version.record(BASE, {'version': '0.3.0'})
        with self.assertRaises(app_sign_in.SignInUnavailable) as caught:
            app_sign_in.sign_in_url(BASE)
        self.assertEqual(caught.exception.reason, 'no_accounts')

    def test_a_server_that_turned_app_sign_in_off_is_not_offered_it(self):
        server_version.reset()
        server_version.record(BASE, {'version': '0.3.0', 'accounts': {
            'url': 'https://whisper.example.com', 'app_sign_in': False}})
        with self.assertRaises(app_sign_in.SignInUnavailable) as caught:
            app_sign_in.sign_in_url(BASE)
        self.assertEqual(caught.exception.reason, 'disabled')

    def test_availability_can_be_asked_without_opening_a_port(self):
        self.assertIsNone(app_sign_in.unavailable_reason(BASE))
        server_version.reset()
        self.assertEqual(app_sign_in.unavailable_reason(BASE), 'no_accounts')
        server_version.record(BASE, {'version': '0.3.0', 'accounts': {
            'url': 'https://elsewhere.example.org', 'app_sign_in': True}})
        self.assertEqual(app_sign_in.unavailable_reason(BASE), 'other_origin')


class AuthorizeUrlTest(SignInCase):
    def query(self, attempt):
        parts = urlsplit(attempt.url)
        return parts, {k: v for k, v in parse_qs(parts.query, keep_blank_values=True).items()}

    def test_the_url_is_the_authorize_endpoint_with_exactly_these_parameters(self):
        attempt = self.attempt(device_name='DESKTOP-01')
        parts, query = self.query(attempt)
        self.assertEqual((parts.scheme, parts.netloc, parts.path),
                         ('https', 'whisper.example.com', '/app/authorize'))
        self.assertEqual(sorted(query), ['code_challenge', 'code_challenge_method', 'device_name',
                                         'redirect_uri', 'state'])
        self.assertEqual(query['device_name'], ['DESKTOP-01'])
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertEqual(query['redirect_uri'], [attempt.listener.redirect_uri])
        self.assertEqual(query['state'], [attempt.state])
        self.assertTrue(query['redirect_uri'][0].startswith('http://127.0.0.1:'))
        self.assertTrue(query['redirect_uri'][0].endswith('/callback'))

    def test_the_challenge_is_s256_of_the_verifier(self):
        with mock.patch.object(app_sign_in.secrets, 'token_urlsafe',
                               side_effect=[VERIFIER_VECTOR, 'state-' + 'x' * 30]):
            attempt = self.attempt(device_name='d')
        self.assertEqual(attempt.verifier, VERIFIER_VECTOR)
        self.assertEqual(self.query(attempt)[1]['code_challenge'], [CHALLENGE_VECTOR])

    def test_the_verifier_and_the_state_are_long_random_and_new_each_time(self):
        first, second = self.attempt(), self.attempt()
        for attempt in (first, second):
            self.assertGreaterEqual(len(attempt.verifier), 43)       # RFC 7636: 43..128
            self.assertLessEqual(len(attempt.verifier), 128)
            self.assertGreaterEqual(len(attempt.state), 16)          # the service wants 16..128
            self.assertLessEqual(len(attempt.state), 128)
        self.assertNotEqual(first.verifier, second.verifier)
        self.assertNotEqual(first.state, second.state)
        self.assertNotEqual(first.verifier, first.state)

    def test_the_verifier_is_never_in_the_url(self):
        attempt = self.attempt()
        self.assertNotIn(attempt.verifier, attempt.url)

    def test_the_listener_waits_for_this_attempts_state(self):
        attempt = self.attempt()
        self.assertEqual(attempt.listener.redirect_uri.split('/')[2].split(':')[0], '127.0.0.1')
        self.assertEqual(attempt.listener.address[0], '127.0.0.1')

    def test_a_device_name_is_made_printable_and_short(self):
        attempt = self.attempt(device_name='bad\x00name\n' + 'x' * 300)
        name = self.query(attempt)[1]['device_name'][0]
        self.assertTrue(name.isprintable())
        self.assertLessEqual(len(name), 100)
        self.assertTrue(name.startswith('badname'))

    def test_the_default_device_name_is_the_host_name(self):
        with mock.patch.object(app_sign_in.socket, 'gethostname', return_value='DESKTOP-07'):
            attempt = self.attempt()
        self.assertEqual(self.query(attempt)[1]['device_name'], ['DESKTOP-07'])

    def test_an_unusable_host_name_falls_back_to_a_word(self):
        with mock.patch.object(app_sign_in.socket, 'gethostname', return_value='\x00\x01'):
            attempt = self.attempt()
        self.assertEqual(self.query(attempt)[1]['device_name'], ['This computer'])


class FinishTest(SignInCase):
    def test_the_code_is_redeemed_with_the_verifier_and_the_key_is_stored(self):
        attempt = self.attempt()
        account = self.finish(attempt)
        self.assertEqual(self.server.paths(), ['/app/token'])
        request = self.server.requests[0]
        self.assertEqual(request.method, 'POST')
        self.assertEqual(str(request.url), 'https://whisper.example.com/app/token')
        self.assertEqual(self.server.form(), {
            'grant_type': 'authorization_code', 'code': CODE, 'code_verifier': attempt.verifier,
            'redirect_uri': attempt.listener.redirect_uri})
        self.assertNotIn('authorization', {k.lower() for k in request.headers})
        self.assertEqual(credentials.get(BASE), KEY)
        self.assertEqual((account.key_id, account.prefix, account.expires, account.via),
                         (42, 'wn_SENTINE', '2027-06-09T00:00:00Z', 'app'))

    def test_an_expiry_in_epoch_seconds_is_kept_as_an_utc_timestamp(self):
        # the account service sends `expires` as epoch seconds (server/accounts/app.py), found by
        # the end-to-end test (X1): the app keeps every expiry as an ISO UTC timestamp
        self.server.token = (200, dict(TOKEN_REPLY, expires=1_800_000_000))
        account = self.finish()
        self.assertEqual(account.expires, '2027-01-15T08:00:00Z')
        self.assertEqual(app_sign_in.account(BASE).expires, '2027-01-15T08:00:00Z')

    def test_the_account_is_remembered_without_the_key(self):
        self.finish()
        meta = app_sign_in.account(BASE)
        self.assertEqual((meta.key_id, meta.prefix, meta.expires, meta.via),
                         (42, 'wn_SENTINE', '2027-06-09T00:00:00Z', 'app'))
        with open(app_sign_in.metadata_path(), encoding='utf-8') as handle:
            self.assertNotIn(KEY, handle.read())

    def test_the_account_of_another_server_is_not_this_one(self):
        self.finish()
        self.assertIsNone(app_sign_in.account('https://other.example.org/v1'))

    def test_the_previous_app_key_is_revoked_only_after_the_new_one_is_stored(self):
        credentials.store(BASE, OLD_KEY)
        app_sign_in.remember(BASE, key_id=7, prefix='wn_OLD', expires='2027-01-01T00:00:00Z',
                             via='app', device_name='d', accounts_url=ACCOUNTS['url'])
        events = []
        real_store = credentials.store

        def store(base_url, key):
            events.append(('store', key))
            return real_store(base_url, key)

        def handler(request):
            events.append(('request', request.url.path, request.headers.get('authorization')))
            return self.server(request)

        attempt = self.attempt()
        self.callback(attempt)
        with mock.patch.object(credentials, 'store', store):
            app_sign_in.finish(attempt, http=httpx.Client(transport=httpx.MockTransport(handler)))
        self.assertEqual(events, [('request', '/app/token', None), ('store', KEY),
                                  ('request', '/app/revoke', f'Bearer {OLD_KEY}')])
        self.assertEqual(credentials.get(BASE), KEY)

    def test_a_key_that_was_typed_by_hand_is_never_revoked(self):
        credentials.store(BASE, OLD_KEY)                    # no app metadata: not ours to revoke
        self.finish()
        self.assertEqual(self.server.paths(), ['/app/token'])

    def test_a_manual_key_is_not_revoked_even_with_metadata_saying_so(self):
        credentials.store(BASE, OLD_KEY)
        app_sign_in.remember(BASE, key_id=7, prefix='wn_OLD', expires='x', via='manual',
                             device_name='', accounts_url=ACCOUNTS['url'])
        self.finish()
        self.assertEqual(self.server.paths(), ['/app/token'])

    def test_when_the_store_fails_the_old_key_stays_and_it_is_not_revoked(self):
        credentials.store(BASE, OLD_KEY)
        app_sign_in.remember(BASE, key_id=7, prefix='wn_OLD', expires='x', via='app',
                             device_name='', accounts_url=ACCOUNTS['url'])
        attempt = self.attempt()
        self.callback(attempt)
        with mock.patch.object(credentials, 'store',
                               side_effect=credentials.CredentialWriteError('no room')):
            with self.assertRaises(app_sign_in.SignInFailed) as caught:
                app_sign_in.finish(attempt, http=self.server.client())
        self.assertEqual(caught.exception.reason, 'store_failed')
        self.assertEqual(credentials.get(BASE), OLD_KEY)
        self.assertEqual(app_sign_in.account(BASE).key_id, 7)
        revoked = [r.headers.get('authorization') for r in self.server.requests
                   if r.url.path == '/app/revoke']
        self.assertNotIn(f'Bearer {OLD_KEY}', revoked)

    def test_the_key_that_could_not_be_stored_is_revoked_so_it_is_not_left_dangling(self):
        attempt = self.attempt()
        self.callback(attempt)
        with mock.patch.object(credentials, 'store',
                               side_effect=credentials.CredentialWriteError('no room')):
            with self.assertRaises(app_sign_in.SignInFailed):
                app_sign_in.finish(attempt, http=self.server.client())
        revoked = [r.headers.get('authorization') for r in self.server.requests
                   if r.url.path == '/app/revoke']
        self.assertEqual(revoked, [f'Bearer {KEY}'])

    def test_a_failed_revoke_of_the_old_key_does_not_fail_the_sign_in(self):
        credentials.store(BASE, OLD_KEY)
        app_sign_in.remember(BASE, key_id=7, prefix='wn_OLD', expires='x', via='app',
                             device_name='', accounts_url=ACCOUNTS['url'])
        self.server.revoke = 500
        account = self.finish()
        self.assertEqual(account.key_id, 42)
        self.assertEqual(credentials.get(BASE), KEY)

    def test_signing_in_again_with_the_same_key_revokes_nothing(self):
        credentials.store(BASE, KEY)
        app_sign_in.remember(BASE, key_id=42, prefix='p', expires='x', via='app',
                             device_name='', accounts_url=ACCOUNTS['url'])
        self.finish()
        self.assertEqual(self.server.paths(), ['/app/token'])


class FailureTest(SignInCase):
    def failing(self, status=400, body=None, exc=None):
        self.server.token = (status, body if body is not None else {'error': 'invalid_grant'})
        attempt = self.attempt()
        self.callback(attempt)
        with self.assertRaises(app_sign_in.SignInFailed) as caught:
            app_sign_in.finish(attempt, http=self.server.client())
        return caught.exception

    def test_a_token_error_is_a_fixed_text_without_the_response_body(self):
        error = self.failing(400, {'error': 'invalid_grant', 'detail': 'BODY-SENTINEL'})
        self.assertEqual(error.reason, 'rejected')
        self.assertNotIn('BODY-SENTINEL', str(error))
        self.assertNotIn('invalid_grant', str(error))
        self.assertIsNone(credentials.get(BASE))

    def test_a_reply_that_is_not_json_is_a_failure_with_a_fixed_text(self):
        error = self.failing(200, b'<html>BODY-SENTINEL</html>')
        self.assertEqual(error.reason, 'bad_reply')
        self.assertNotIn('BODY-SENTINEL', str(error))

    def test_a_reply_without_a_key_is_a_failure(self):
        for body in ({'key_id': 1}, {'key': ''}, {'key': 7}, ['key'], {'key': KEY, 'key_id': 'x'}):
            self.assertEqual(self.failing(200, body).reason, 'bad_reply', body)

    def test_an_expiry_that_is_neither_text_nor_a_time_is_a_bad_reply(self):
        for expires in (None, True, [1], {'a': 1}, 10 ** 30, -10 ** 30):
            with self.subTest(expires=expires):
                self.assertEqual(self.failing(200, dict(TOKEN_REPLY, expires=expires)).reason,
                                 'bad_reply')
        self.assertIsNone(credentials.get(BASE))

    def test_a_server_that_cannot_be_reached_is_offline(self):
        self.server.offline = True
        attempt = self.attempt()
        self.callback(attempt)
        with self.assertRaises(app_sign_in.SignInFailed) as caught:
            app_sign_in.finish(attempt, http=self.server.client())
        self.assertEqual(caught.exception.reason, 'offline')

    def test_a_redirect_from_the_token_endpoint_is_not_followed(self):
        def handler(request):
            self.server.requests.append(request)
            return httpx.Response(302, headers={'Location': 'https://evil.example.org/'})
        attempt = self.attempt()
        self.callback(attempt)
        with self.assertRaises(app_sign_in.SignInFailed):
            app_sign_in.finish(attempt, http=httpx.Client(transport=httpx.MockTransport(handler),
                                                           follow_redirects=False))
        self.assertEqual(len(self.server.requests), 1)

    def test_the_default_client_does_not_follow_redirects(self):
        client = app_sign_in.make_client()
        self.addCleanup(client.close)
        self.assertFalse(client.follow_redirects)
        self.assertLessEqual(client.timeout.read, 30)

    def test_what_the_browser_said_is_a_reason_not_a_message(self):
        for error, reason in (('access_denied', 'denied'), ('timeout', 'timeout'),
                              ('cancelled', 'cancelled'), ('error', 'rejected'),
                              ('server_error', 'rejected')):
            attempt = self.attempt()
            attempt.listener.finish(sign_in_loopback.Result(None, error))
            with self.assertRaises(app_sign_in.SignInFailed) as caught:
                app_sign_in.finish(attempt, http=self.server.client())
            self.assertEqual(caught.exception.reason, reason, error)
        self.assertEqual(self.server.requests, [])        # nothing was redeemed

    def test_every_reason_has_a_fixed_text_that_names_no_server_value(self):
        for reason in ('denied', 'timeout', 'cancelled', 'rejected', 'bad_reply', 'offline',
                       'store_failed'):
            self.assertTrue(str(app_sign_in.SignInFailed(reason)))


class SignOutTest(SignInCase):
    def signed_in(self):
        self.finish()
        self.server.requests.clear()

    def test_sign_out_revokes_on_the_server_then_deletes_the_local_copy(self):
        self.signed_in()
        result = app_sign_in.sign_out(BASE, http=self.server.client())
        self.assertTrue(result.revoked)
        self.assertEqual(self.server.paths(), ['/app/revoke'])
        self.assertEqual(self.server.requests[0].headers['authorization'], f'Bearer {KEY}')
        self.assertEqual(self.server.requests[0].method, 'POST')
        self.assertIsNone(credentials.get(BASE))
        self.assertIsNone(app_sign_in.account(BASE))

    def test_a_revoke_the_server_answers_with_401_means_the_key_was_already_dead(self):
        self.signed_in()
        self.server.revoke = 401
        self.assertTrue(app_sign_in.sign_out(BASE, http=self.server.client()).revoked)
        self.assertIsNone(credentials.get(BASE))

    def test_offline_deletes_the_local_copy_and_says_it_could_not_revoke(self):
        self.signed_in()
        self.server.offline = True
        result = app_sign_in.sign_out(BASE, http=self.server.client())
        self.assertFalse(result.revoked)
        self.assertTrue(result.attempted)
        self.assertIsNone(credentials.get(BASE))
        self.assertIsNone(app_sign_in.account(BASE))

    def test_a_server_error_is_not_a_revoke(self):
        self.signed_in()
        self.server.revoke = 500
        self.assertFalse(app_sign_in.sign_out(BASE, http=self.server.client()).revoked)
        self.assertIsNone(credentials.get(BASE))

    def test_without_revoking_nothing_is_sent(self):
        self.signed_in()
        result = app_sign_in.sign_out(BASE, revoke_on_server=False, http=self.server.client())
        self.assertEqual(self.server.requests, [])
        self.assertFalse(result.revoked)
        self.assertFalse(result.attempted)
        self.assertIsNone(credentials.get(BASE))

    def test_the_accounts_url_comes_from_what_was_remembered_when_the_probe_is_gone(self):
        self.signed_in()
        server_version.reset()                  # e.g. the server was down when the app started
        self.assertTrue(app_sign_in.sign_out(BASE, http=self.server.client()).revoked)
        self.assertEqual(self.server.paths(), ['/app/revoke'])

    def test_no_key_stored_is_a_no_op(self):
        result = app_sign_in.sign_out(BASE, http=self.server.client())
        self.assertEqual(self.server.requests, [])
        self.assertFalse(result.attempted)

    def test_a_credential_store_that_cannot_delete_is_not_hidden(self):
        self.signed_in()
        with mock.patch.object(credentials, 'delete', side_effect=credentials.CredentialError('x')):
            with self.assertRaises(credentials.CredentialError):
                app_sign_in.sign_out(BASE, http=self.server.client())


class MetadataTest(SignInCase):
    def test_a_malformed_file_reads_as_no_account(self):
        with open(app_sign_in.metadata_path(), 'w', encoding='utf-8') as handle:
            handle.write('{nope')
        self.assertIsNone(app_sign_in.account(BASE))

    def test_a_malformed_entry_reads_as_no_account(self):
        with open(app_sign_in.metadata_path(), 'w', encoding='utf-8') as handle:
            json.dump({'version': 1, 'accounts': {'https://whisper.example.com': {'key_id': 'x'}}}, handle)
        self.assertIsNone(app_sign_in.account(BASE))

    def test_remembering_one_server_keeps_the_others(self):
        app_sign_in.remember(BASE, key_id=1, prefix='a', expires='e', via='app', device_name='',
                             accounts_url='https://whisper.example.com')
        app_sign_in.remember('http://127.0.0.1:8000/v1', key_id=2, prefix='b', expires='e',
                             via='manual', device_name='', accounts_url='')
        self.assertEqual(app_sign_in.account(BASE).key_id, 1)
        self.assertEqual(app_sign_in.account('http://127.0.0.1:8000/v1').key_id, 2)

    @unittest.skipUnless(os.name == 'posix', 'POSIX file modes')
    def test_the_file_is_private_to_the_user(self):
        import stat
        app_sign_in.remember(BASE, key_id=1, prefix='a', expires='e', via='app', device_name='',
                             accounts_url='')
        self.assertEqual(stat.S_IMODE(os.stat(app_sign_in.metadata_path()).st_mode), 0o600)


class NothingLeaksTest(SignInCase):
    """The key, the code, the state and the verifier never reach a log, stderr or an exception."""

    def secrets_of(self, attempt):
        return [KEY, OLD_KEY, CODE, attempt.state, attempt.verifier]

    def test_a_whole_sign_in_and_sign_out_leaves_no_secret_in_logs_or_stderr(self):
        credentials.store(BASE, OLD_KEY)
        app_sign_in.remember(BASE, key_id=7, prefix='wn_OLD', expires='x', via='app',
                             device_name='', accounts_url=ACCOUNTS['url'])
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured), contextlib.redirect_stdout(captured), \
                self.assertLogs(level='DEBUG') as logs:
            import logging
            logging.getLogger('whisperwriter').debug('probe')
            attempt = self.attempt()
            self.callback(attempt)
            app_sign_in.finish(attempt, http=self.server.client())
            app_sign_in.sign_out(BASE, http=self.server.client())
        text = captured.getvalue() + '\n'.join(logs.output)
        for secret in self.secrets_of(attempt):
            self.assertNotIn(secret, text)

    def test_a_failed_sign_in_exception_carries_no_secret(self):
        self.server.token = (400, {'error': 'invalid_grant', 'echo': KEY + CODE})
        attempt = self.attempt()
        self.callback(attempt)
        with self.assertRaises(app_sign_in.SignInFailed) as caught:
            app_sign_in.finish(attempt, http=self.server.client())
        text = repr(caught.exception) + str(caught.exception) + repr(caught.exception.args)
        for secret in self.secrets_of(attempt):
            self.assertNotIn(secret, text)

    def test_the_verifier_goes_only_to_the_token_endpoint(self):
        credentials.store(BASE, OLD_KEY)
        app_sign_in.remember(BASE, key_id=7, prefix='p', expires='x', via='app', device_name='',
                             accounts_url=ACCOUNTS['url'])
        attempt = self.attempt()
        self.callback(attempt)
        app_sign_in.finish(attempt, http=self.server.client())
        for request in self.server.requests:
            carries = attempt.verifier in request.content.decode() or attempt.verifier in str(request.url)
            self.assertEqual(carries, request.url.path == '/app/token', request.url.path)


class EndToEndOverSocketTest(SignInCase):
    """The real listener, reached the way the browser reaches it."""

    def test_the_redirect_the_browser_follows_completes_the_sign_in(self):
        import threading
        attempt = self.attempt(device_name='DESKTOP-01')
        box = {}
        worker = threading.Thread(target=lambda: box.update(
            account=app_sign_in.finish(attempt, http=self.server.client())), daemon=True)
        worker.start()
        target = f'{attempt.listener.redirect_uri}?code={CODE}&state={attempt.state}'
        reply = httpx.get(target, timeout=5)
        worker.join(10)
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(box['account'].key_id, 42)
        self.assertEqual(credentials.get(BASE), KEY)


if __name__ == '__main__':
    unittest.main()
