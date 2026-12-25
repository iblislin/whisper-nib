# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service (server/accounts/, server plan Task 15; #20, server/DESIGN-accounts.md):
OpenID Connect sign-in, gated on ID-token claims, and self-service API keys.

The identity provider is tests/accounts_fake_idp.py, in process, with a throwaway RSA key; no
tenant, client id, secret or host here is real. The browser is a TestClient on an https base URL
(the session cookie is `Secure`, so an http client would never send it back).

Without the account service's dependencies (server/requirements-dev.txt) this module skips at
class level (a module-level SkipTest would crash tools/run_tests_parallel.py); CI's gateway-unit
job sets REQUIRE_GATEWAY_DEPS=1.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_accounts -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import logging
import os
import re
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MISSING = None
try:
    import fastapi  # noqa: F401
    import httpx
    import joserfc  # noqa: F401
    import uvicorn
    import yaml
    from fastapi.testclient import TestClient

    from accounts import admins as admins_mod
    from accounts import app as accounts_app
    from accounts import bootstrap_admin, config, oidc
    from gateway import accounting, keys

    from tests import accounts_fake_idp as fake
except ImportError as _missing:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = ('account service dependencies missing (%s); install server/requirements-dev.txt, '
               'see the module docstring' % _missing.name)

NOON = 1_800_000_000 - (1_800_000_000 % 86400) + 12 * 3600
PUBLIC = 'https://accounts.example.test'
TENANT = 'tenant-a'
OTHER_TENANT = 'tenant-b'
GROUP_OK = 'group-ok'
GITLAB_GROUP = 'team/whisper'
SECRET = 'SECRET-VALUE-0123456789-abcdef'
COOKIE = '__Host-wn_session'
KEY_RE = re.compile(r'wn_[A-Za-z0-9_-]{43}')


class Clock:
    def __init__(self, now=float(NOON)):
        self.now = now

    def __call__(self):
        return self.now


@contextlib.contextmanager
def captured_logs():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    old = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield stream
    finally:
        root.removeHandler(handler)
        root.setLevel(old)


def csrf_of(page):
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


@unittest.skipIf(MISSING, MISSING)
class AccountsCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.clock = Clock()
        self.db = os.path.join(self.tmp, 'keys.db')
        self.idps = {
            'entra': fake.FakeIdP('https://entra.idp.test/%s/v2.0' % TENANT, 'client-entra',
                                  SECRET, self.clock),
            'corp': fake.FakeIdP('https://corp.idp.test/%s/v2.0' % TENANT, 'client-corp',
                                 SECRET + '-corp', self.clock),
            'gitlab': fake.FakeIdP('https://gitlab.idp.test', 'client-gitlab',
                                   SECRET + '-gitlab', self.clock)}
        self.write_providers()
        self.client = self.browser()

    # ---- fixtures --------------------------------------------------------------------------

    def secret_file(self, name, value):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(value + '\n')       # a trailing newline, as an editor or `echo` leaves one
        return path

    def write_providers(self, mutate=None):
        entries = [
            {'id': 'entra', 'issuer_url': self.idps['entra'].issuer,
             'client_id': 'client-entra', 'client_secret_file':
             self.secret_file('entra.secret', self.idps['entra'].client_secret),
             'scopes': ['openid', 'profile'], 'gate': [{'claim': 'tid', 'equals': TENANT}]},
            {'id': 'corp', 'issuer_url': self.idps['corp'].issuer, 'client_id': 'client-corp',
             'client_secret_file': self.secret_file('corp.secret', self.idps['corp'].client_secret),
             'gate': [{'claim': 'tid', 'equals': TENANT},
                      {'claim': 'groups', 'contains_any': [GROUP_OK, 'group-also']}]},
            {'id': 'gitlab', 'issuer_url': self.idps['gitlab'].issuer, 'client_id': 'client-gitlab',
             'client_secret_file': self.secret_file('gitlab.secret',
                                                    self.idps['gitlab'].client_secret),
             'gate': {'claim': 'groups_direct', 'contains_any': [GITLAB_GROUP]}}]
        if mutate:
            mutate(entries)
        self.providers_file = os.path.join(self.tmp, 'providers.yaml')
        with open(self.providers_file, 'w', encoding='utf-8') as f:
            yaml.safe_dump(entries, f)

    def settings(self, **over):
        values = {'providers_file': self.providers_file, 'public_url': PUBLIC,
                  'key_db': self.db, 'session_secret_file': self.secret_file('session', 'k' * 40)}
        values.update(over)
        return config.Settings(_env_file=None, **values)

    def make_app(self, **settings):
        return accounts_app.create_app(self.settings(**settings),
                                       http_client=fake.http_client(*self.idps.values()),
                                       clock=self.clock)

    def browser(self, **settings):
        client = TestClient(self.make_app(**settings), base_url=PUBLIC, follow_redirects=False)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    @property
    def store(self):
        return keys.KeyStore(self.db, clock=self.clock)

    @property
    def accounting(self):
        return accounting.Accounting(self.db, clock=self.clock)

    # ---- the browser's moves ---------------------------------------------------------------

    def claims(self, provider, sub):
        if provider == 'gitlab':
            return {'sub': sub, 'groups_direct': [GITLAB_GROUP]}
        base = {'sub': sub, 'tid': TENANT}
        return {**base, 'groups': [GROUP_OK]} if provider == 'corp' else base

    def callback(self, provider='entra', sub='alice', client=None, claims=None, **tamper):
        """Drive /login then the provider then /callback; the callback's response."""
        client = client or self.client
        start = client.get('/login/%s' % provider)
        self.assertEqual(start.status_code, 302, start.text)
        url = self.idps[provider].authorize(
            start.headers['location'], claims if claims is not None else self.claims(provider, sub),
            **tamper)
        return client.get(url)

    def sign_in(self, provider='entra', sub='alice', client=None, **kw):
        client = client or self.client
        response = self.callback(provider, sub, client, **kw)
        self.assertEqual(response.status_code, 303, response.text)
        self.assertEqual(response.headers['location'], '/keys')
        return client

    def other_browser(self, provider='entra', sub='bob'):
        client = self.browser()
        return self.sign_in(provider, sub, client)

    def csrf(self, client):
        return csrf_of(client.get('/keys').text)

    def issue(self, client, name='laptop', expires_days='30', **form):
        return client.post('/keys', data={'csrf': self.csrf(client), 'name': name,
                                          'expires_days': expires_days, **form})

    def audit(self, action):
        return self.accounting.audit_rows(action)


# ---- sign-in ------------------------------------------------------------------------------

class SignInTest(AccountsCase):
    def test_login_with_gate_claim_ok(self):
        start = self.client.get('/login/entra')
        self.assertEqual(start.status_code, 302)
        parts = urllib.parse.urlsplit(start.headers['location'])
        query = dict(urllib.parse.parse_qsl(parts.query))
        self.assertEqual((parts.scheme, parts.netloc, parts.path),
                         ('https', 'entra.idp.test', '/%s/v2.0/authorize' % TENANT))
        self.assertEqual(query['redirect_uri'], PUBLIC + '/callback/entra')
        self.assertEqual(query['client_id'], 'client-entra')
        self.assertEqual(set(query['scope'].split()), {'openid', 'profile'})
        self.assertEqual(query['code_challenge_method'], 'S256')
        self.assertGreaterEqual(len(query['state']), 32)
        self.assertGreaterEqual(len(query['nonce']), 32)
        self.assertNotEqual(query['state'], query['nonce'])
        callback = self.idps['entra'].authorize(start.headers['location'],
                                                {'sub': 'alice', 'tid': TENANT})
        done = self.client.get(callback)
        self.assertEqual((done.status_code, done.headers['location']), (303, '/keys'))
        self.assertEqual(self.client.get('/keys').status_code, 200)
        self.assertEqual([(r.actor, r.target, r.detail) for r in self.audit('sign_in')],
                         [('entra:alice', 'entra', {'result': 'ok'})])

    def test_state_and_nonce_differ_between_logins(self):
        first = urllib.parse.parse_qs(urllib.parse.urlsplit(
            self.client.get('/login/entra').headers['location']).query)
        second = urllib.parse.parse_qs(urllib.parse.urlsplit(
            self.client.get('/login/entra').headers['location']).query)
        self.assertNotEqual(first['state'], second['state'])
        self.assertNotEqual(first['nonce'], second['nonce'])
        self.assertNotEqual(first['code_challenge'], second['code_challenge'])

    def test_session_cookie_is_secure_httponly_samesite_lax(self):
        response = self.callback()
        cookie = response.headers['set-cookie'].lower()
        self.assertIn('secure', cookie)
        self.assertIn('httponly', cookie)
        self.assertIn('samesite=lax', cookie)
        login = self.client.get('/login/entra')
        for header in login.headers.get_list('set-cookie'):
            self.assertTrue(all(attr in header.lower() for attr in
                                ('secure', 'httponly', 'samesite=lax')), header)

    def test_session_cookie_uses_the_host_prefix(self):
        # __Host-: the browser refuses it unless it is Secure, Path=/ and has no Domain, so a
        # sibling subdomain cannot plant or overwrite it
        for response in (self.client.get('/login/entra'), self.callback()):
            headers = response.headers.get_list('set-cookie')
            self.assertEqual(len(headers), 1)
            parts = [p.strip().lower() for p in headers[0].split(';')]
            self.assertTrue(parts[0].startswith('__host-wn_session='), parts[0])
            self.assertIn('secure', parts)
            self.assertIn('path=/', parts)
            self.assertFalse([p for p in parts if p.startswith('domain')], parts)
        out = self.client.post('/logout', data={'csrf': self.csrf(self.client)})
        parts = [p.strip().lower() for p in out.headers['set-cookie'].split(';')]
        self.assertTrue(parts[0].startswith('__host-wn_session='), parts[0])
        self.assertTrue('secure' in parts and 'path=/' in parts, parts)   # else it cannot delete
        self.assertEqual(self.client.get('/keys').status_code, 303)

    def test_unknown_provider_is_404(self):
        self.assertEqual(self.client.get('/login/nope').status_code, 404)
        self.assertEqual(self.client.get('/callback/nope?code=x&state=y').status_code, 404)

    def test_wrong_tenant_rejected(self):
        response = self.callback('entra', claims={'sub': 'mallory', 'tid': OTHER_TENANT})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get('/keys').status_code, 303)    # not signed in
        rows = self.audit('sign_in')
        self.assertEqual([(r.actor, r.detail) for r in rows],
                         [('entra:mallory', {'result': 'denied'})])
        self.assertNotIn(OTHER_TENANT, response.text)       # the page never echoes claims

    def test_missing_gate_claim_rejected(self):
        response = self.callback('entra', claims={'sub': 'mallory'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.audit('sign_in')[0].detail, {'result': 'denied'})

    def test_group_gate(self):
        self.sign_in('corp', 'alice')                                    # tid and group both fit
        denied = (
            {'sub': 'x', 'tid': TENANT, 'groups': ['some-other-group']},
            {'sub': 'x', 'tid': TENANT},                                 # no groups claim at all
            {'sub': 'x', 'tid': OTHER_TENANT, 'groups': [GROUP_OK]},     # group fits, tenant not
            {'sub': 'x', 'tid': TENANT, 'groups': 'group-ok-and-more'})  # a string is not a member
        for claims in denied:
            client = self.browser()
            self.assertEqual(self.callback('corp', client=client, claims=claims).status_code, 403,
                             claims)
        self.sign_in('corp', 'carol', client=self.browser(),
                     claims={'sub': 'carol', 'tid': TENANT, 'groups': ['x', 'group-also']})

    def test_gitlab_groups_direct_gate(self):
        self.sign_in('gitlab', 'alice')
        outsider = self.callback('gitlab', client=self.browser(),
                                 claims={'sub': 'eve', 'groups_direct': ['other/group']})
        self.assertEqual(outsider.status_code, 403)

    def test_same_subject_at_two_providers_is_two_accounts(self):
        a = self.sign_in('entra', 'same-sub', client=self.browser())
        b = self.sign_in('gitlab', 'same-sub', client=self.browser())
        self.issue(a, 'from-entra')
        self.assertIn('from-entra', a.get('/keys').text)
        self.assertNotIn('from-entra', b.get('/keys').text)
        self.assertEqual({(r.owner_provider, r.owner_subject) for r in self.store.list()},
                         {('entra', 'same-sub')})

    def test_id_token_bad_signature_rejected(self):
        response = self.callback('entra', key=fake.OTHER_KEY)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get('/keys').status_code, 303)
        self.assertEqual([r.detail for r in self.audit('sign_in')], [{'result': 'invalid_token'}])

    def test_expired_id_token_rejected(self):
        response = self.callback('entra', expires_in=-3600)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get('/keys').status_code, 303)

    def test_id_token_missing_required_claims_rejected(self):
        for omitted in ('exp', 'nonce', 'sub', 'iss', 'aud'):
            client = self.browser()
            response = self.callback('entra', client=client, omit=(omitted,))
            self.assertEqual(response.status_code, 400, omitted)
            self.assertEqual(client.get('/keys').status_code, 303, omitted)

    def test_expiry_leeway_is_small(self):
        # a token that expired 10 minutes ago is refused; one that expired seconds ago is the
        # clock-skew allowance (60 s) and is not
        self.assertEqual(self.callback('entra', client=self.browser(),
                                       expires_in=-600).status_code, 400)
        self.assertEqual(self.callback('entra', client=self.browser(),
                                       expires_in=-30).status_code, 303)

    def test_wrong_audience_and_issuer_rejected(self):
        for tamper in ({'aud': 'some-other-client'}, {'iss': 'https://evil.idp.test/x'}):
            client = self.browser()
            self.assertEqual(self.callback('entra', client=client, **tamper).status_code, 400,
                             tamper)
            self.assertEqual(client.get('/keys').status_code, 303)

    def test_nonce_and_state_checked(self):
        # state: a callback whose state is not the one this browser was given never reaches the
        # provider's token endpoint, and signs nobody in
        idp = self.idps['entra']
        response = self.callback('entra', state='forged-state')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(idp.token_requests(), [])
        self.assertEqual(self.client.get('/keys').status_code, 303)
        # nonce: a token answering a different nonce is refused even though it is signed
        client = self.browser()
        response = self.callback('entra', client=client, nonce='some-other-nonce')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(idp.token_requests()), 1)      # control: that one DID get that far
        self.assertEqual(client.get('/keys').status_code, 303)

    def test_a_failed_callback_spends_the_login(self):
        # whoever answers a login with a wrong state does not leave it open for a second try
        start = self.client.get('/login/entra')
        good = self.idps['entra'].authorize(start.headers['location'],
                                            {'sub': 'alice', 'tid': TENANT})
        self.assertEqual(self.client.get(good.replace('state=', 'state=x')).status_code, 400)
        self.assertEqual(self.client.get(good).status_code, 400)
        self.assertEqual(self.client.get('/keys').status_code, 303)

    def test_callback_without_a_login_is_rejected(self):
        start = self.client.get('/login/entra')
        url = self.idps['entra'].authorize(start.headers['location'],
                                           {'sub': 'alice', 'tid': TENANT})
        fresh = self.browser()                   # a browser that never started the login
        self.assertEqual(fresh.get(url).status_code, 400)
        self.assertEqual(self.idps['entra'].token_requests(), [])

    def test_callback_for_another_provider_is_rejected(self):
        start = self.client.get('/login/entra')
        url = self.idps['entra'].authorize(start.headers['location'],
                                           {'sub': 'alice', 'tid': TENANT})
        swapped = url.replace('/callback/entra', '/callback/gitlab')
        self.assertEqual(self.client.get(swapped).status_code, 400)
        self.assertEqual(self.client.get('/keys').status_code, 303)

    def test_callback_cannot_be_replayed(self):
        start = self.client.get('/login/entra')
        url = self.idps['entra'].authorize(start.headers['location'],
                                           {'sub': 'alice', 'tid': TENANT})
        before = self.client.cookies[COOKIE]             # the cookie as the login left it
        self.assertEqual(self.client.get(url).status_code, 303)
        # the same URL again, in the signed-in browser: the login transaction is spent
        self.assertEqual(self.client.get(url).status_code, 400)
        # the same URL with the ORIGINAL cookie (an attacker who captured both): the provider's
        # one-time code is spent too
        thief = self.browser()
        thief.cookies.set(COOKIE, before, domain='accounts.example.test')
        self.assertGreaterEqual(thief.get(url).status_code, 400)
        self.assertEqual(thief.get('/keys').status_code, 303)

    def test_login_transaction_expires(self):
        start = self.client.get('/login/entra')
        url = self.idps['entra'].authorize(start.headers['location'],
                                           {'sub': 'alice', 'tid': TENANT})
        self.clock.now += 3600
        self.assertEqual(self.client.get(url).status_code, 400)

    def test_provider_error_is_not_a_sign_in(self):
        self.client.get('/login/entra')
        response = self.client.get('/callback/entra?error=access_denied&state=whatever')
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('access_denied', response.text)
        self.assertEqual(self.client.get('/keys').status_code, 303)

    def test_forged_or_tampered_session_cookie_is_signed_out(self):
        self.sign_in()
        cookie = self.client.cookies[COOKIE]
        body, _, mac = cookie.partition('.')
        for forged in (body + '.' + 'A' * len(mac), 'garbage', body, body + '.' + mac + 'x'):
            self.client.cookies.set(COOKIE, forged, domain='accounts.example.test')
            self.assertEqual(self.client.get('/keys').status_code, 303, forged)

    def test_session_expires(self):
        self.sign_in()
        self.clock.now += 8 * 3600 + 60
        self.assertEqual(self.client.get('/keys').status_code, 303)

    def test_logout_signs_out(self):
        self.sign_in()
        response = self.client.post('/logout', data={'csrf': self.csrf(self.client)})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.client.get('/keys').status_code, 303)

    # ---- audience and key set --------------------------------------------------------------

    def test_several_audiences_need_azp_naming_this_client(self):
        client_id = self.idps['entra'].client_id
        good = {'sub': 'a', 'tid': TENANT}
        cases = ((['client-entra', 'other-api'], good, 400),                 # no azp
                 (['client-entra', 'other-api'], {**good, 'azp': 'other-api'}, 400),
                 (['client-entra', 'other-api'], {**good, 'azp': client_id}, 303),
                 ([client_id], good, 303),                                   # one audience
                 (client_id, {**good, 'azp': 'someone-else'}, 400))          # azp, if there
        for aud, claims, status in cases:
            response = self.callback('entra', client=self.browser(), claims=claims, aud=aud)
            self.assertEqual(response.status_code, status, (aud, claims))

    def test_jwks_is_cached_for_an_hour_and_then_fetched_again(self):
        idp = self.idps['entra']          # one browser throughout: the cache is per app instance
        self.sign_in('entra', 'a')
        self.assertEqual(len(idp.jwks_requests()), 1)
        self.clock.now += 1800
        self.sign_in('entra', 'b')
        self.assertEqual(len(idp.jwks_requests()), 1)       # still cached half an hour later
        self.clock.now += 1900
        self.sign_in('entra', 'c')
        self.assertEqual(len(idp.jwks_requests()), 2)

    def test_a_rotated_signing_key_is_picked_up(self):
        idp = self.idps['entra']
        self.sign_in('entra', 'a')
        idp.rotate()
        self.clock.now += 30
        self.sign_in('entra', 'b')
        self.assertEqual(len(idp.jwks_requests()), 2)

    def test_a_sign_in_that_begins_near_the_end_of_the_session_has_its_full_time(self):
        def cookie_age(response):
            return int(re.search(r'max-age=(\d+)', response.headers['set-cookie'], re.I)[1])
        self.client.get('/login/entra')
        self.clock.now += 599                   # the first try was left lying; its cookie has a second left
        self.assertEqual(cookie_age(self.client.get('/login/entra')), 600)

    def test_nobody_stays_signed_in_longer_by_beginning_a_sign_in(self):
        self.sign_in()
        self.assertEqual(self.client.get('/keys').status_code, 200)
        self.clock.now += 8 * 3600 - 60          # session_hours, less a minute
        self.client.get('/login/entra')
        self.clock.now += 61
        self.assertNotEqual(self.client.get('/keys', follow_redirects=False).status_code, 200)

    # ---- audit volume ----------------------------------------------------------------------

    def test_repeated_denied_sign_ins_are_audited_once_per_ten_minutes(self):
        def deny(sub):        # one browser, hence one app: the coalescing is per process
            response = self.callback('entra', claims={'sub': sub, 'tid': OTHER_TENANT})
            self.assertEqual(response.status_code, 403)

        for _ in range(5):
            deny('mallory')
        self.assertEqual([r.actor for r in self.audit('sign_in')], ['entra:mallory'])
        deny('eve')                                              # someone else: their own row
        self.assertEqual([r.actor for r in self.audit('sign_in')],
                         ['entra:mallory', 'entra:eve'])
        self.clock.now += 599
        deny('mallory')
        self.assertEqual(len(self.audit('sign_in')), 2)
        self.clock.now += 2
        deny('mallory')
        self.assertEqual(len(self.audit('sign_in')), 3)

    def test_repeated_invalid_tokens_are_audited_once_per_ten_minutes(self):
        for _ in range(4):
            response = self.callback('entra', key=fake.OTHER_KEY)
            self.assertEqual(response.status_code, 400)
        self.assertEqual([r.detail for r in self.audit('sign_in')], [{'result': 'invalid_token'}])
        self.clock.now += 601
        self.callback('entra', key=fake.OTHER_KEY)
        self.assertEqual(len(self.audit('sign_in')), 2)

    def test_a_successful_sign_in_is_always_audited(self):
        for _ in range(3):
            self.sign_in('entra', 'alice', client=self.browser())
        self.assertEqual(len(self.audit('sign_in')), 3)

    def test_audit_failure_does_not_turn_a_sign_in_into_an_error(self):
        broken = mock.patch.object(accounting.Accounting, 'audit',
                                   side_effect=sqlite3.OperationalError('disk I/O error'))
        with broken, captured_logs() as logged:
            ok = self.callback('entra', client=self.browser())
            denied = self.callback('entra', client=self.browser(),
                                   claims={'sub': 'm', 'tid': OTHER_TENANT})
        self.assertEqual((ok.status_code, denied.status_code), (303, 403))    # not 500
        self.assertIn('OperationalError', logged.getvalue())
        self.assertNotIn('disk I/O', logged.getvalue())

    def test_client_secret_read_from_file_never_logged(self):
        idp = self.idps['entra']
        with captured_logs() as logged:
            client = self.sign_in()
            page = client.get('/keys').text
            self.issue(client)
            denied = self.callback('entra', client=self.browser(), claims={'sub': 'm'})
            self.assertEqual(denied.status_code, 403)
        # control: the secret really was read from the file (newline stripped) and used
        self.assertEqual(idp.secrets_seen, [idp.client_secret, idp.client_secret])
        for where, text in (('logs', logged.getvalue()), ('page', page), ('denied', denied.text),
                            ('cookie', str(dict(client.cookies)))):
            self.assertNotIn(idp.client_secret, text, where)
        with open(self.db, 'rb') as f:
            self.assertNotIn(idp.client_secret.encode(), f.read())
        for provider in config.load_providers(self.providers_file).values():
            self.assertNotIn(provider.client_secret, repr(provider))


class HeadersTest(AccountsCase):
    def test_security_headers_on_every_response(self):
        self.sign_in()
        for path in ('/', '/health', '/nope', '/login/entra', '/login/nope', '/keys'):
            response = self.client.get(path)
            headers = response.headers
            self.assertEqual(headers['x-content-type-options'], 'nosniff', path)
            self.assertEqual(headers['x-frame-options'], 'DENY', path)
            self.assertIn('no-store', headers['cache-control'], path)
            self.assertIn("frame-ancestors 'none'", headers['content-security-policy'], path)
            self.assertEqual(headers['referrer-policy'], 'no-referrer', path)
            self.assertEqual(headers['strict-transport-security'], 'max-age=31536000', path)

    def test_health_carries_no_data(self):
        response = self.browser().get('/health')
        self.assertEqual((response.status_code, response.json()), (200, {'status': 'ok'}))

    def test_callback_query_never_reaches_the_access_log(self):
        # a real uvicorn on loopback: the authorization code and state ride in the query string
        probe = '/callback/entra?code=SENTINEL-CODE&state=SENTINEL-STATE'

        def served_log(make_config, watch):
            """What the loggers named in `watch` heard while one request for `probe` was served.
            (uvicorn logs accesses only while the access logger has a handler, so the quiet
            run listens on the root logger alone and leaves uvicorn.access untouched.)"""
            sock = socket.socket()
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
            sock.close()
            server = uvicorn.Server(make_config(self.make_app(), port))
            stream = io.StringIO()
            handler = logging.StreamHandler(stream)
            loggers = [logging.getLogger(name) for name in watch]
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 15
                while not server.started and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(server.started, 'the test server did not start')
                for logger in loggers:
                    logger.addHandler(handler)
                reply = httpx.get('http://127.0.0.1:%d%s' % (port, probe), trust_env=False)
                self.assertEqual(reply.status_code, 400)
            finally:
                server.should_exit = True
                thread.join(15)
                for logger in loggers:
                    logger.removeHandler(handler)
            return stream.getvalue()

        # control: a server that does log accesses shows the query, so the instrument can see it
        loud = served_log(lambda app, port: uvicorn.Config(
            app, host='127.0.0.1', port=port, log_level='info', access_log=True),
            ('uvicorn.access', ''))
        self.assertIn('SENTINEL-CODE', loud)
        quiet = served_log(lambda app, port: accounts_app.uvicorn_config(
            self.settings(host='127.0.0.1', port=port), app), ('',))
        self.assertNotIn('SENTINEL', quiet)
        self.assertFalse(logging.getLogger('uvicorn.access').hasHandlers())
        self.assertFalse(accounts_app.uvicorn_config(self.settings(), self.make_app()).access_log)

    def test_docs_and_openapi_are_not_served(self):
        for path in ('/docs', '/redoc', '/openapi.json'):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    def test_error_pages_do_not_echo_the_request(self):
        response = self.client.get('/callback/entra?code=SENTINEL-CODE&state=SENTINEL-STATE')
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('SENTINEL', response.text)
        response = self.client.get('/keys/SENTINEL-ID/revoke')
        self.assertEqual(response.status_code, 405)
        self.assertNotIn('SENTINEL', response.text)


# ---- self-service keys --------------------------------------------------------------------

class KeysTest(AccountsCase):
    def setUp(self):
        super().setUp()
        self.alice = self.sign_in('entra', 'alice')

    def test_signed_out_users_get_nothing(self):
        out = self.browser()
        self.assertEqual((out.get('/keys').status_code, out.get('/keys').headers['location']),
                         (303, '/'))
        response = out.post('/keys', data={'csrf': 'x', 'name': 'sneaky'})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.store.list(), [])

    def test_landing_page_lists_the_providers(self):
        page = self.browser().get('/').text
        for provider in ('entra', 'corp', 'gitlab'):
            self.assertIn('/login/%s' % provider, page)

    def test_issued_key_shown_once(self):
        response = self.issue(self.alice, 'laptop')
        self.assertEqual(response.status_code, 200)
        found = KEY_RE.findall(response.text)
        self.assertEqual(len(found), 1)
        key = found[0]
        self.assertIn('no-store', response.headers['cache-control'])
        again = self.alice.get('/keys')
        self.assertNotIn(key, again.text)                          # not the key ...
        self.assertEqual(KEY_RE.findall(again.text), [])
        self.assertIn(key[:11], again.text)                        # ... only wn_ + 8 characters
        self.assertNotIn(key[:12], again.text)
        self.assertIn('laptop', again.text)

    def test_issued_key_works_and_is_stored_hashed_for_the_signed_in_owner(self):
        key = KEY_RE.search(self.issue(self.alice, 'laptop').text).group(0)
        record = self.store.lookup(key)
        self.assertEqual((record.owner_provider, record.owner_subject, record.name, record.role),
                         ('entra', 'alice', 'laptop', 'user'))
        self.assertEqual(record.expires, NOON + 30 * 86400)
        with open(self.db, 'rb') as f:
            self.assertNotIn(key.encode(), f.read())
        row = sqlite3.connect(self.db).execute('SELECT prefix, hash FROM keys').fetchone()
        self.assertEqual(row[0], key[3:11])

    def test_expiry_is_applied(self):
        key = KEY_RE.search(self.issue(self.alice, 'short', expires_days='30').text).group(0)
        self.assertEqual(self.store.lookup(key).expires, NOON + 30 * 86400)

    def test_bad_form_values_issue_nothing(self):
        for form in ({'name': ''}, {'name': '   '}, {'name': 'x' * 101},
                     {'name': 'ok', 'expires_days': '0'}, {'name': 'ok', 'expires_days': '-3'},
                     {'name': 'ok', 'expires_days': 'soon'}, {'name': 'ok', 'expires_days': 'nan'},
                     {'name': 'ok', 'expires_days': '99999'}):
            response = self.alice.post('/keys', data={'csrf': self.csrf(self.alice), **form})
            self.assertEqual(response.status_code, 400, form)
            self.assertEqual(KEY_RE.findall(response.text), [])
        self.assertEqual(self.store.list(), [])

    def test_expiry_cap_from_settings(self):
        client = self.sign_in(client=self.browser(max_key_days=90), sub='cap')
        self.assertEqual(self.issue(client, 'a', expires_days='90').status_code, 200)
        self.assertEqual(self.issue(client, 'b', expires_days='91').status_code, 400)
        self.assertEqual(self.issue(client, 'c', expires_days='').status_code, 400)  # "never"
        self.assertEqual(self.issue(client, 'd', expires_days='0').status_code, 400)
        self.assertEqual(self.store.list(owner=('entra', 'cap'))[0].expires, NOON + 90 * 86400)

    def test_default_settings_cap_key_lifetime_at_90_days(self):
        # the gate is checked at sign-in only, so a key must not outlive it forever by default
        # "not set" is None, not 90: only then can an app key tell an operator's explicit cap
        # from the default (#48 decision 7); the web form still treats None as 90
        self.assertIsNone(config.Settings(_env_file=None, public_url=PUBLIC,
                                          key_db=self.db).max_key_days)
        for days in ('', '   ', '0', '91', '365'):
            response = self.issue(self.alice, 'x', expires_days=days)
            self.assertEqual(response.status_code, 400, days)
            self.assertEqual(KEY_RE.findall(response.text), [], days)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(self.issue(self.alice, 'ok', expires_days='90').status_code, 200)
        self.assertIn('at most 90 days', self.alice.get('/keys').text)   # the form says so

    def test_cap_zero_allows_a_key_that_never_expires(self):
        client = self.sign_in(client=self.browser(max_key_days=0), sub='free')
        key = KEY_RE.search(self.issue(client, 'forever', expires_days='').text).group(0)
        self.assertIsNone(self.store.lookup(key).expires)

    def test_key_count_cap(self):
        client = self.sign_in(client=self.browser(max_keys_per_user=2), sub='cap')
        self.assertEqual(self.issue(client, 'a').status_code, 200)
        self.assertEqual(self.issue(client, 'b').status_code, 200)
        self.assertEqual(self.issue(client, 'c').status_code, 400)
        record = self.store.list(owner=('entra', 'cap'))[0]
        self.store.revoke(record.id)                      # a revoked key frees its place
        self.assertEqual(self.issue(client, 'd').status_code, 200)

    def test_concurrent_issue_requests_cannot_exceed_the_key_cap(self):
        # eight browsers (eight app instances on one database, as eight workers would be) post
        # at the same moment; the window between counting and inserting is widened on purpose
        racers = [self.sign_in(client=self.browser(max_keys_per_user=3), sub='racer')
                  for _ in range(8)]
        tokens = [self.csrf(c) for c in racers]
        real_hash, statuses = keys._hash, []
        barrier = threading.Barrier(len(racers))

        def slow_hash(key):
            time.sleep(0.05)
            return real_hash(key)

        def post(client, token):
            barrier.wait()
            statuses.append(client.post('/keys', data={'csrf': token, 'name': 'r',
                                                       'expires_days': '30'}).status_code)

        with mock.patch.object(keys, '_hash', slow_hash):
            threads = [threading.Thread(target=post, args=pair) for pair in zip(racers, tokens)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        self.assertEqual(sorted(statuses), [200] * 3 + [400] * 5)
        self.assertEqual(len(self.store.list(owner=('entra', 'racer'))), 3)
        self.assertEqual(len(self.audit('key_issued')), 3)

    def test_audit_failure_after_issue_still_shows_the_key(self):
        broken = mock.patch.object(accounting.Accounting, 'audit',
                                   side_effect=sqlite3.OperationalError('disk I/O error'))
        with broken, captured_logs() as logged:
            response = self.issue(self.alice, 'laptop')
        self.assertEqual(response.status_code, 200)            # not a bare 500 and a hidden key
        key = KEY_RE.search(response.text).group(0)
        self.assertIsNotNone(self.store.lookup(key))
        self.assertIn('OperationalError', logged.getvalue())
        self.assertNotIn('disk I/O', logged.getvalue())
        self.assertNotIn(key, logged.getvalue())

    def test_audit_failure_after_revoke_still_revokes(self):
        key = KEY_RE.search(self.issue(self.alice, 'laptop').text).group(0)
        record = self.store.lookup(key)
        token = self.csrf(self.alice)
        broken = mock.patch.object(accounting.Accounting, 'audit',
                                   side_effect=sqlite3.OperationalError('disk I/O error'))
        with broken, captured_logs() as logged:
            response = self.alice.post('/keys/%d/revoke' % record.id, data={'csrf': token})
        self.assertEqual((response.status_code, response.headers['location']), (303, '/keys'))
        self.assertIsNone(self.store.lookup(key))
        self.assertIn('OperationalError', logged.getvalue())

    def test_user_supplied_name_is_escaped(self):
        self.issue(self.alice, '<script>alert(1)</script>')
        page = self.alice.get('/keys').text
        self.assertNotIn('<script>alert(1)', page)
        self.assertIn('&lt;script&gt;', page)

    def test_user_sees_only_own_keys(self):
        bob = self.other_browser('entra', 'bob')
        self.issue(self.alice, 'alices-laptop')
        self.issue(bob, 'bobs-phone')
        self.assertIn('alices-laptop', self.alice.get('/keys').text)
        self.assertNotIn('bobs-phone', self.alice.get('/keys').text)
        self.assertIn('bobs-phone', bob.get('/keys').text)
        self.assertNotIn('alices-laptop', bob.get('/keys').text)

    def test_user_revokes_own_key(self):
        key = KEY_RE.search(self.issue(self.alice, 'laptop').text).group(0)
        record = self.store.lookup(key)
        response = self.alice.post('/keys/%d/revoke' % record.id,
                                   data={'csrf': self.csrf(self.alice)})
        self.assertEqual((response.status_code, response.headers['location']), (303, '/keys'))
        self.assertIsNone(self.store.lookup(key))
        self.assertIn('revoked', self.alice.get('/keys').text)

    def test_user_cannot_revoke_others_key(self):
        bob = self.other_browser('entra', 'bob')
        bobs_key = KEY_RE.search(self.issue(bob, 'bobs-phone').text).group(0)
        bobs = self.store.lookup(bobs_key)
        response = self.alice.post('/keys/%d/revoke' % bobs.id,
                                   data={'csrf': self.csrf(self.alice)})
        self.assertEqual(response.status_code, 404)           # not "forbidden": no existence leak
        self.assertIsNotNone(self.store.lookup(bobs_key))
        self.assertEqual(self.audit('key_revoked'), [])
        self.assertEqual(self.alice.post('/keys/9999/revoke',
                                         data={'csrf': self.csrf(self.alice)}).status_code, 404)
        self.assertEqual(self.alice.post('/admin/keys/%d/revoke' % bobs.id,
                                         data={'csrf': self.csrf(self.alice)}).status_code, 403)
        self.assertIsNotNone(self.store.lookup(bobs_key))

    def test_post_without_csrf_rejected(self):
        key = KEY_RE.search(self.issue(self.alice, 'laptop').text).group(0)
        record = self.store.lookup(key)
        good = self.csrf(self.alice)
        attempts = (('/keys', {'name': 'forged'}), ('/keys', {'name': 'forged', 'csrf': ''}),
                    ('/keys', {'name': 'forged', 'csrf': 'not-the-token'}),
                    ('/keys', {'name': 'forged', 'csrf': good[:-1] + 'x'}),
                    ('/keys/%d/revoke' % record.id, {}),
                    ('/keys/%d/revoke' % record.id, {'csrf': 'not-the-token'}),
                    ('/logout', {}), ('/logout', {'csrf': 'not-the-token'}))
        for path, form in attempts:
            self.assertEqual(self.alice.post(path, data=form).status_code, 403, (path, form))
        self.assertEqual([r.name for r in self.store.list()], ['laptop'])
        self.assertIsNotNone(self.store.lookup(key))
        self.assertEqual(self.alice.get('/keys').status_code, 200)         # still signed in
        control = self.alice.post('/keys', data={'name': 'x', 'csrf': good, 'expires_days': '30'})
        self.assertEqual(control.status_code, 200)                         # it does work

    def test_csrf_token_is_per_session(self):
        bob = self.other_browser('entra', 'bob')
        self.assertNotEqual(self.csrf(self.alice), self.csrf(bob))
        response = self.alice.post('/keys', data={'name': 'x', 'csrf': self.csrf(bob)})
        self.assertEqual(response.status_code, 403)

    def test_audit_records_key_ids_and_prefixes_only(self):
        with captured_logs() as logged:
            key = KEY_RE.search(self.issue(self.alice, 'laptop').text).group(0)
            record = self.store.lookup(key)
            self.alice.post('/keys/%d/revoke' % record.id, data={'csrf': self.csrf(self.alice)})
        issued, revoked = self.audit('key_issued'), self.audit('key_revoked')
        self.assertEqual([(r.actor, r.target, r.detail) for r in issued],
                         [('entra:alice', 'key:%d' % record.id, {'prefix': 'wn_' + key[3:11]})])
        self.assertEqual([(r.actor, r.target, r.detail) for r in revoked],
                         [('entra:alice', 'key:%d' % record.id, {'prefix': 'wn_' + key[3:11]})])
        self.assertNotIn(key, logged.getvalue())
        with open(self.db, 'rb') as f:
            self.assertNotIn(key.encode(), f.read())

    def test_revoking_twice_audits_once(self):
        key = KEY_RE.search(self.issue(self.alice, 'laptop').text).group(0)
        record = self.store.lookup(key)
        for _ in range(2):
            self.alice.post('/keys/%d/revoke' % record.id, data={'csrf': self.csrf(self.alice)})
        self.assertEqual(len(self.audit('key_revoked')), 1)


# ---- usage on the admin page and on the keys page (#46) ----------------------------------

def table_rows(page, table_id):
    """The cell texts of each body row of the table `table_id` on a page, [[str]]."""
    table = re.search(r'<table[^>]* id="%s"[^>]*>(.*?)</table>' % table_id, page, re.S)
    assert table, 'no table %s on the page' % table_id
    body = re.search(r'<tbody>(.*?)</tbody>', table.group(1), re.S).group(1)
    return [[re.sub(r'<[^>]+>', '', cell).strip() for cell in
             re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.S)]
            for row in re.findall(r'<tr>(.*?)</tr>', body, re.S)]


class UsageViewTest(AccountsCase):
    """The server-wide summary, the per-user ranking, the daily chart and the model/device table
    on the admin page; a person's own totals on the keys page. Counts and durations only."""

    def setUp(self):
        super().setUp()
        self.alice = self.sign_in('entra', 'alice')
        self.bob = self.other_browser('entra', 'bob')
        self.carol = self.other_browser('entra', 'carol')
        admins_mod.Admins(self.db).grant('entra', 'alice')
        self.bobs = self.store.lookup(KEY_RE.search(self.issue(self.bob, 'bobs-phone').text)
                                      .group(0)).id
        self.bobs_second = self.store.lookup(KEY_RE.search(self.issue(self.bob, 'bobs-pc').text)
                                             .group(0)).id
        self.carols = self.store.lookup(KEY_RE.search(self.issue(self.carol, 'c').text)
                                        .group(0)).id
        book = self.accounting
        for _ in range(3):
            book.record_usage(self.bobs, 10.0, 2.0, 200, outcome='ok', queue_s=0.5, tokens=100,
                              model='turbo', device='cuda')
        book.record_usage(self.bobs, 0.0, 0.0, 429, outcome='limited')
        book.record_usage(self.bobs_second, 4.0, 1.0, 200, outcome='ok', tokens=40,
                          model='turbo', device='cuda')
        book.record_usage(self.carols, 5.0, 5.0, 200, outcome='ok', tokens=50, model='small',
                          device='cpu')
        book.record_usage(None, 0.0, 0.0, 401, outcome='refused')
        self.clock.now = NOON - 8 * 86400          # older than the 7 days, inside the 30
        book.record_usage(self.bobs, 20.0, 20.0, 200, outcome='ok', tokens=7,
                          model='turbo', device='cuda')
        self.clock.now = NOON - 40 * 86400         # outside every window
        book.record_usage(self.carols, 99.0, 99.0, 200, outcome='ok')
        self.clock.now = NOON

    def admin_page(self):
        response = self.alice.get('/admin')
        self.assertEqual(response.status_code, 200)
        return response.text

    def test_the_summary_has_today_7_days_and_30_days(self):
        rows = table_rows(self.admin_page(), 'usage-summary')
        self.assertEqual([r[0] for r in rows], ['Today', 'Last 7 days', 'Last 30 days'])
        # period, requests, ok, refused, over limit, busy, upstream, invalid, audio, processing,
        # queue wait, tokens
        self.assertEqual(rows[0][1:], ['7', '5', '1', '1', '0', '0', '0', '39.0', '12.0', '1.5',
                                       '390'])
        self.assertEqual(rows[1][1:], rows[0][1:])         # the 8-days-ago request is outside
        self.assertEqual(rows[2][1:], ['8', '6', '1', '1', '0', '0', '0', '59.0', '32.0', '1.5',
                                       '397'])

    def test_the_summary_is_header_labelled_in_fomantic_classes(self):
        page = self.admin_page()
        self.assertIn('<table class="ui compact celled striped unstackable table app-stack" '
                      'id="usage-summary">', page)
        for label in ('Requests', 'Succeeded', 'Refused (401/403)', 'Over limit (429)',
                      'Busy (503)', 'Upstream error', 'Invalid', 'Audio (s)',
                      'Processing (s)', 'Queue wait (s)', 'Tokens (est.)'):
            self.assertIn('<th class="right aligned">%s</th>' % label, page)

    def test_users_are_ranked_by_processing_time_over_30_days(self):
        rows = table_rows(self.admin_page(), 'usage-users')
        # rank, owner, keys used, requests, failed, audio, processing, tokens
        self.assertEqual([(r[0], r[1]) for r in rows], [('1', 'entra:bob'), ('2', 'entra:carol')])
        self.assertEqual(rows[0][2:], ['2', '6', '1', '54.0', '27.0', '347'])     # both keys
        self.assertEqual(rows[1][2:], ['1', '1', '0', '5.0', '5.0', '50'])        # no 40-d row

    def test_a_user_who_was_not_active_is_not_ranked(self):
        owners = [r[1] for r in table_rows(self.admin_page(), 'usage-users')]
        self.assertNotIn('entra:alice', owners)

    def test_the_ranking_is_bounded(self):
        for i in range(60):
            key = self.store.issue(('entra', 'bulk-%02d' % i), 'k', expires=NOON + 86400)
            self.accounting.record_usage(self.store.lookup(key).id, 1.0, 100.0 + i, 200,
                                         outcome='ok')
        rows = table_rows(self.admin_page(), 'usage-users')
        self.assertEqual(len(rows), 50)
        self.assertEqual(rows[0][1], 'entra:bulk-59')                 # the most processing time
        self.assertIn('Showing the top 50 of 62', self.admin_page())

    def test_models_and_devices(self):
        rows = table_rows(self.admin_page(), 'usage-models')
        # model, device, requests, audio, processing, tokens (30 days); the labels of the rows
        # that never reached a decoder are shown as "(none)"
        self.assertEqual((rows[0][0], rows[0][1]), ('turbo', 'cuda'))   # most processing first
        by_label = {(r[0], r[1]): r[2:] for r in rows}
        self.assertEqual(by_label[('turbo', 'cuda')], ['5', '54.0', '27.0', '347'])
        self.assertEqual(by_label[('small', 'cpu')], ['1', '5.0', '5.0', '50'])
        self.assertEqual(by_label[('(none)', '(none)')], ['2', '0.0', '0.0', '0'])

    def test_the_chart_is_a_server_rendered_svg_with_a_bar_per_day(self):
        page = self.admin_page()
        svg = re.search(r'<svg class="app-chart".*?</svg>', page, re.S).group(0)
        self.assertIn('role="img"', svg)
        self.assertEqual(svg.count('<g class="app-day">'), 30)
        self.assertNotIn('style=', svg)
        self.assertNotIn('xmlns', svg)          # inline in HTML: no outside URL anywhere
        # today: 7 requests, 2 not ok (limited, refused); the bar says so in its tooltip
        self.assertIn('<title>%s: 7 requests, 2 failed</title>'
                      % time.strftime('%Y-%m-%d', time.gmtime(NOON)), svg)
        # a day with nothing is a day with no height, not a gap in the row of bars
        quiet = time.strftime('%Y-%m-%d', time.gmtime(NOON - 3 * 86400))
        self.assertIn('<title>%s: 0 requests, 0 failed</title>' % quiet, svg)

    def test_the_bar_heights_follow_the_counts(self):
        svg = re.search(r'<svg class="app-chart".*?</svg>', self.admin_page(), re.S).group(0)
        days = re.findall(r'<g class="app-day"><title>([^<]*)</title>(.*?)</g>', svg, re.S)
        heights = {}
        for title, bars in days:
            ok = re.search(r'class="app-bar-ok"[^>]*height="([\d.]+)"', bars)
            fail = re.search(r'class="app-bar-fail"[^>]*height="([\d.]+)"', bars)
            heights[title.split(':')[0]] = (float(ok.group(1)) if ok else 0.0,
                                            float(fail.group(1)) if fail else 0.0)
        today = time.strftime('%Y-%m-%d', time.gmtime(NOON))
        eight = time.strftime('%Y-%m-%d', time.gmtime(NOON - 8 * 86400))
        ok_today, fail_today = heights[today]
        ok_old, fail_old = heights[eight]
        self.assertGreater(ok_today, ok_old)           # 5 ok against 1
        self.assertGreater(ok_today / fail_today, 2)   # 5 ok against 2 failed: ratio 2.5
        self.assertEqual(fail_old, 0.0)

    def test_an_empty_database_still_renders_the_page(self):
        with sqlite3.connect(self.db) as db:
            db.execute('DELETE FROM usage_daily')
            db.execute('DELETE FROM usage_server_daily')
        page = self.admin_page()
        self.assertEqual(table_rows(page, 'usage-users'), [])
        self.assertEqual(table_rows(page, 'usage-summary')[0][1:3], ['0', '0'])
        self.assertIn('<svg class="app-chart"', page)

    def test_the_page_has_numbers_and_labels_never_a_key_or_text(self):
        page = self.admin_page()
        self.assertNotRegex(page, KEY_RE)
        self.assertNotIn('style=', page)

    def test_a_person_sees_their_own_totals_only(self):
        page = self.bob.get('/keys').text
        rows = table_rows(page, 'usage-mine')
        self.assertEqual([r[0] for r in rows], ['Today', 'Last 7 days', 'Last 30 days'])
        # period, requests, succeeded, failed, audio, processing, tokens
        self.assertEqual(rows[0][1:], ['5', '4', '1', '34.0', '7.0', '340'])
        self.assertEqual(rows[2][1:], ['6', '5', '1', '54.0', '27.0', '347'])
        carols = table_rows(self.carol.get('/keys').text, 'usage-mine')
        self.assertEqual(carols[0][1:], ['1', '1', '0', '5.0', '5.0', '50'])

    def test_a_revoked_key_still_counts_in_the_totals_of_its_owner(self):
        self.store.revoke(self.bobs)
        rows = table_rows(self.bob.get('/keys').text, 'usage-mine')
        self.assertEqual(rows[0][1], '5')

    def test_the_keys_page_of_a_signed_in_user_with_no_usage_says_zero(self):
        dave = self.other_browser('entra', 'dave')
        rows = table_rows(dave.get('/keys').text, 'usage-mine')
        self.assertEqual([r[1:] for r in rows], [['0', '0', '0', '0.0', '0.0', '0']] * 3)

    def test_another_persons_numbers_are_not_on_the_page(self):
        page = self.bob.get('/keys').text
        self.assertNotIn('entra:carol', page)
        self.assertNotIn('usage-users', page)


# ---- administrators -----------------------------------------------------------------------

class AdminTest(AccountsCase):
    def setUp(self):
        super().setUp()
        self.alice = self.sign_in('entra', 'alice')
        self.bob = self.other_browser('entra', 'bob')
        self.bobs_key = KEY_RE.search(self.issue(self.bob, 'bobs-phone').text).group(0)
        admins_mod.Admins(self.db).grant('entra', 'alice')

    def test_admin_can(self):
        page = self.alice.get('/admin')
        self.assertEqual(page.status_code, 200)
        self.assertIn('bobs-phone', page.text)
        self.assertIn('entra:bob', page.text)
        bobs = self.store.lookup(self.bobs_key)
        response = self.alice.post('/admin/keys/%d/revoke' % bobs.id,
                                   data={'csrf': self.csrf(self.alice)})
        self.assertEqual((response.status_code, response.headers['location']), (303, '/admin'))
        self.assertIsNone(self.store.lookup(self.bobs_key))
        self.assertEqual([(r.actor, r.target) for r in self.audit('key_revoked')],
                         [('entra:alice', 'key:%d' % bobs.id)])

    def test_admin_page_shows_usage_and_recent_audit(self):
        bobs = self.store.lookup(self.bobs_key)
        self.accounting.record_usage(bobs.id, 12.5, 1.0, 200)
        self.accounting.record_usage(bobs.id, 7.5, 1.0, 500)
        page = self.alice.get('/admin').text
        self.assertRegex(page, r'<td class="right aligned" data-label="Requests">2</td>\s*'
                               r'<td class="right aligned" data-label="Audio \(s\)">20\.0</td>')
        self.assertIn('sign_in', page)
        self.assertIn('key_issued', page)

    def test_admin_page_is_bounded(self):
        book = self.accounting
        for i in range(60):
            book.audit('system', 'admin_action', 'x', new='row-%03d' % i)
        for i in range(205):
            self.store.issue(('entra', 'bulk'), 'bulk-%03d' % i, expires=NOON + 86400)
        page = self.alice.get('/admin').text
        self.assertIn('row-059', page)                  # the newest audit events ...
        self.assertNotIn('row-000', page)               # ... and only 50 of them
        self.assertEqual(page.count('<code>{'), 50)
        self.assertIn('bulk-204', page)                 # the newest keys ...
        self.assertNotIn('bulk-000', page)              # ... up to 200
        self.assertIn('newest 200 of 206', page)        # and it says so

    def test_non_admin_forbidden(self):
        self.assertEqual(self.bob.get('/admin').status_code, 403)
        alices_key = KEY_RE.search(self.issue(self.alice, 'a').text).group(0)
        record = self.store.lookup(alices_key)
        response = self.bob.post('/admin/keys/%d/revoke' % record.id,
                                 data={'csrf': self.csrf(self.bob)})
        self.assertEqual(response.status_code, 403)
        self.assertIsNotNone(self.store.lookup(alices_key))
        self.assertNotIn('/admin', self.bob.get('/keys').text)     # no link either
        self.assertIn('/admin', self.alice.get('/keys').text)

    def test_signed_out_gets_redirected_from_admin(self):
        self.assertEqual(self.browser().get('/admin').status_code, 303)

    def test_admin_post_needs_csrf(self):
        bobs = self.store.lookup(self.bobs_key)
        response = self.alice.post('/admin/keys/%d/revoke' % bobs.id, data={'csrf': 'nope'})
        self.assertEqual(response.status_code, 403)
        self.assertIsNotNone(self.store.lookup(self.bobs_key))

    def test_admin_of_one_provider_is_not_admin_of_another(self):
        other = self.sign_in('gitlab', 'alice', client=self.browser())      # same sub, other idp
        self.assertEqual(other.get('/admin').status_code, 403)

    def test_removed_admin_loses_the_role_at_once(self):
        with sqlite3.connect(self.db) as db:
            db.execute('DELETE FROM account_admins')
        self.assertEqual(self.alice.get('/admin').status_code, 403)

    def test_bootstrap_admin_command(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = bootstrap_admin.main(['--db', self.db, '--provider', 'gitlab',
                                         '--subject', 'root-user'])
            again = bootstrap_admin.main(['--db', self.db, '--provider', 'gitlab',
                                          '--subject', 'root-user'])
        self.assertEqual((code, again), (0, 0))
        self.assertTrue(admins_mod.Admins(self.db).is_admin('gitlab', 'root-user'))
        self.assertFalse(admins_mod.Admins(self.db).is_admin('entra', 'root-user'))
        rows = self.audit('admin_action')
        self.assertEqual([(r.actor, r.target, r.detail) for r in rows][:1],
                         [('bootstrap_admin', 'gitlab:root-user', {'new': 'admin'})])
        signed = self.sign_in('gitlab', 'root-user', client=self.browser())
        self.assertEqual(signed.get('/admin').status_code, 200)

    def test_bootstrap_admin_refuses_bad_arguments(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bootstrap_admin.main(['--db', self.db, '--provider', 'Bad Id!',
                                                   '--subject', 'x']), 2)
            self.assertEqual(bootstrap_admin.main(['--db', self.db, '--provider', 'entra',
                                                   '--subject', '']), 2)
            self.assertEqual(bootstrap_admin.main(['--provider', 'entra', '--subject', 'x']), 2)


# ---- configuration ------------------------------------------------------------------------

class ConfigTest(AccountsCase):
    def refused(self, mutate, fragment):
        self.write_providers(mutate)
        with self.assertRaises(config.KeyConfigError) as ctx:
            config.load_providers(self.providers_file)
        self.assertIn(fragment, str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception))

    def test_providers_load(self):
        providers = config.load_providers(self.providers_file)
        self.assertEqual(set(providers), {'entra', 'corp', 'gitlab'})
        self.assertEqual(providers['entra'].scopes, ('openid', 'profile'))
        self.assertEqual(providers['corp'].scopes, ('openid',))
        self.assertEqual(len(providers['corp'].gates), 2)
        self.assertEqual(len(providers['gitlab'].gates), 1)
        self.assertEqual(providers['entra'].client_secret, self.idps['entra'].client_secret)

    def move_gitlab(self, **extra):
        """The `gitlab` id now names another address."""
        self.write_providers(
            lambda e: e[2].update(issuer_url='https://elsewhere.idp.test', **extra))

    def test_an_id_pointed_at_another_sign_in_service_is_refused_at_the_start(self):
        # #355: its keys and rights would go to whoever has the same ids there
        self.make_app()
        self.move_gitlab()
        for attempt in ('first', 'again: the refusal recorded nothing'):
            with self.subTest(attempt), self.assertRaises(config.KeyConfigError) as ctx:
                self.make_app()
            self.assertIn('gitlab', str(ctx.exception))
            self.assertIn('https://gitlab.idp.test', str(ctx.exception))
            self.assertNotIn(SECRET, str(ctx.exception))

    def test_an_id_that_left_the_list_is_still_remembered(self):
        self.make_app()
        self.write_providers(lambda e: e.pop(2))
        self.make_app()
        self.move_gitlab()
        with self.assertRaises(config.KeyConfigError):
            self.make_app()

    def test_the_same_service_at_a_new_address_is_confirmed_with_the_old_one(self):
        self.make_app()
        self.move_gitlab(previous_issuer_url='https://not-the-old-one.idp.test')
        with self.assertRaises(config.KeyConfigError):
            self.make_app()
        self.move_gitlab(previous_issuer_url='https://gitlab.idp.test')
        self.make_app()
        self.move_gitlab()                      # recorded: the line is not needed any more
        self.make_app()

    def test_provider_without_gate_refused(self):
        self.refused(lambda e: e[0].pop('gate'), 'gate')
        self.refused(lambda e: e[0].update(gate=[]), 'gate')

    def test_bad_gate_refused(self):
        self.refused(lambda e: e[0].update(gate=[{'claim': 'tid'}]), 'exactly one')
        self.refused(lambda e: e[0].update(gate=[{'claim': 'tid', 'equals': 'a',
                                                  'contains_any': ['b']}]), 'exactly one')
        self.refused(lambda e: e[0].update(gate=[{'claim': 'g', 'contains_any': []}]),
                     'contains_any')
        self.refused(lambda e: e[0].update(gate=[{'equals': 'a'}]), 'claim')
        self.refused(lambda e: e[0].update(gate=[{'claim': 'tid', 'equals': 'a', 'typo': 1}]),
                     'unknown')

    def test_missing_or_empty_secret_file_refused(self):
        self.refused(lambda e: e[0].update(client_secret_file=os.path.join(self.tmp, 'absent')),
                     'cannot read')
        empty = os.path.join(self.tmp, 'empty')
        open(empty, 'w').close()
        self.refused(lambda e: e[0].update(client_secret_file=empty), 'empty')

    def test_http_issuer_and_bad_ids_refused(self):
        self.refused(lambda e: e[0].update(issuer_url='http://insecure.idp.test'), 'https')
        self.refused(lambda e: e[0].update(id='Has Space'), 'id')
        self.refused(lambda e: e[1].update(id='entra'), 'twice')
        self.refused(lambda e: e[0].pop('client_id'), 'client_id')

    def test_empty_or_unreadable_list_refused(self):
        with open(self.providers_file, 'w') as f:
            f.write('[]\n')
        with self.assertRaises(config.KeyConfigError):
            config.load_providers(self.providers_file)
        with self.assertRaises(config.KeyConfigError):
            config.load_providers(os.path.join(self.tmp, 'absent.yaml'))

    def test_public_url_must_be_https(self):
        for bad in ('http://accounts.example.test', 'accounts.example.test'):
            with self.assertRaises(config.KeyConfigError):
                self.make_app(public_url=bad)

    def test_public_url_https_accepted(self):
        for good in ('https://accounts.example.test', 'https://accounts.example.test:8443/'):
            with self.subTest(public_url=good):
                self.assertIsNotNone(self.make_app(public_url=good))

    def test_public_url_http_accepted_for_loopback_hosts(self):
        for good in ('http://localhost:8080', 'http://127.0.0.1', 'http://[::1]:9000',
                     'http://localhost/'):
            with self.subTest(public_url=good):
                self.assertIsNotNone(self.make_app(public_url=good))

    def test_public_url_http_refused_for_other_hosts_and_shapes(self):
        for bad in ('http://localhost.example.com', 'http://127.0.0.1.nip.io',
                    'http://example.com', 'http://127.0.0.2', 'http://localhost/path',
                    'http://localhost@example.com', 'http://localhost:8080@example.com',
                    'ftp://localhost:8080'):
            with self.subTest(public_url=bad), self.assertRaises(config.KeyConfigError):
                self.make_app(public_url=bad)

    def test_an_empty_max_key_days_is_the_same_as_not_set(self):
        # Compose passes `${ACCOUNTS_MAX_KEY_DAYS:-}`: an unset variable arrives as ''
        with mock.patch.dict(os.environ, {'WHISPERNIB_ACCOUNTS_MAX_KEY_DAYS': ''}):
            settings = config.Settings(_env_file=None, public_url=PUBLIC, key_db=self.db)
        self.assertIsNone(settings.max_key_days)
        with mock.patch.dict(os.environ, {'WHISPERNIB_ACCOUNTS_MAX_KEY_DAYS': '45'}):
            settings = config.Settings(_env_file=None, public_url=PUBLIC, key_db=self.db)
        self.assertEqual(settings.max_key_days, 45)

    def test_app_key_lifetime(self):
        def lifetime(**over):
            return config.app_key_lifetime_days(self.settings(**over))
        self.assertEqual(lifetime(), 180)                                  # nothing set
        self.assertEqual(lifetime(max_key_days=90), 90)                    # an explicit smaller cap
        self.assertEqual(lifetime(max_key_days=0), 180)                    # web keys never expire
        self.assertEqual(lifetime(app_key_days=30, max_key_days=90), 30)
        self.assertEqual(lifetime(max_key_days=365), 180)                  # a larger cap does not stretch it

    def test_app_key_days_below_one_refused_at_start(self):
        for bad in (0, -1):
            with self.subTest(app_key_days=bad), self.assertRaises(config.KeyConfigError):
                self.make_app(app_key_days=bad)
        self.assertIsNotNone(self.make_app(app_key_days=1))

    def test_short_session_secret_refused(self):
        with self.assertRaises(config.KeyConfigError):
            self.make_app(session_secret_file=self.secret_file('short', 'tiny'))

    def test_discovery_issuer_must_match_configuration(self):
        idp = self.idps['entra']
        idp.claimed_issuer = 'https://entra.idp.test/%s/v2.0' % OTHER_TENANT
        response = self.client.get('/login/entra')
        self.assertEqual(response.status_code, 502)            # never sent anyone to that provider
        self.assertNotIn('location', response.headers)


# ---- loopback http (a local sign-in test) -------------------------------------------------

class LoopbackHttpTest(AccountsCase):
    """An http public_url on a loopback host. The redirect URI keeps the loopback address, and the
    session cookie stays Secure: browsers treat http://localhost as a secure context and accept
    Secure and __Host- cookies there, so nothing downgrades the cookie for this case."""

    def test_loopback_redirect_uri_and_secure_session_cookie(self):
        # httpx, like http.cookiejar, never sends a Secure cookie back over http. A browser that
        # treats http://localhost as a secure context does, so the test sends the cookies by hand.
        client = TestClient(self.make_app(public_url='http://localhost:8080'),
                            base_url='http://localhost:8080', follow_redirects=False)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        start = client.get('/login/entra')
        self.assertEqual(start.status_code, 302)
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(start.headers['location']).query))
        self.assertEqual(query['redirect_uri'], 'http://localhost:8080/callback/entra')
        login_cookie = start.headers['set-cookie'].split(';')[0]
        callback = self.idps['entra'].authorize(start.headers['location'],
                                                {'sub': 'alice', 'tid': TENANT})
        done = client.get(callback, headers={'Cookie': login_cookie})
        self.assertEqual((done.status_code, done.headers['location']), (303, '/keys'))
        cookie = done.headers['set-cookie']
        self.assertTrue(cookie.startswith(COOKIE + '='), cookie)
        self.assertIn('Secure', cookie.split('; '))
        self.assertIn('HttpOnly', cookie.split('; '))
        session_cookie = cookie.split(';')[0]
        self.assertEqual(client.get('/keys', headers={'Cookie': session_cookie}).status_code, 200)


# ---- Fomantic UI web pages (0.3.0; .claude/rules/ui-design.md, "Web pages") -----------------

STATIC_DIR = os.path.join(REPO, 'server', 'accounts', 'static', 'fomantic')
CSS_URL = '/static/fomantic/fomantic.css'
CSP = ("default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; "
       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
APP_CSS_URL = '/static/app/app.css'


def css_without_comments(text):
    return re.sub(r'/\*.*?\*/', '', text, flags=re.S)


class Page:
    """The tags of one HTML page: what it loads and which Fomantic classes it uses."""

    def __init__(self, text):
        from html.parser import HTMLParser
        self.tags = []
        page = self

        class Collect(HTMLParser):
            def handle_starttag(self, tag, attrs):
                page.tags.append((tag, dict(attrs)))
        Collect().feed(text)

    def with_classes(self, *wanted, tag=None):
        return [t for t in self.tags if (tag is None or t[0] == tag)
                and set(wanted) <= set((t[1].get('class') or '').split())]

    def references(self):
        """Every URL the page would fetch or post to."""
        return [attrs[name] for _, attrs in self.tags for name in ('href', 'src', 'action')
                if name in attrs]


@unittest.skipIf(MISSING, MISSING)
class StaticFilesTest(AccountsCase):
    def test_css_is_served_with_its_type_and_a_long_cache(self):
        response = self.client.get(CSS_URL)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers['content-type'].startswith('text/css'),
                        response.headers['content-type'])
        self.assertRegex(response.headers['cache-control'], r'max-age=\d{7,}')
        self.assertIn('immutable', response.headers['cache-control'])
        self.assertNotIn('no-store', response.headers['cache-control'])
        self.assertEqual(response.headers['x-content-type-options'], 'nosniff')
        self.assertIn('.ui.table', response.text)

    def test_fonts_are_served_as_fonts(self):
        fonts = sorted(os.listdir(os.path.join(STATIC_DIR, 'fonts')))
        self.assertGreaterEqual(len(fonts), 4, 'control: the vendored fonts are found')
        for name in fonts:
            response = self.client.get('/static/fomantic/fonts/' + name)
            self.assertEqual(response.status_code, 200, name)
            self.assertEqual(response.headers['content-type'], 'font/woff2', name)
            self.assertEqual(response.content[:4], b'wOF2', name)
            self.assertIn('immutable', response.headers['cache-control'], name)

    def test_every_url_in_the_css_is_served_by_this_service(self):
        css = css_without_comments(self.client.get(CSS_URL).text)
        urls = re.findall(r'url\(([^)]*)\)', css)
        self.assertGreaterEqual(len(urls), 4, 'control: the css names its fonts')
        for ref in urls:
            ref = ref.strip('\'"')
            self.assertFalse(ref.startswith(('http:', 'https:', '//', 'data:')), ref)
            response = self.client.get('/static/fomantic/' + ref)
            self.assertEqual(response.status_code, 200, ref)

    def test_path_traversal_is_refused(self):
        secret_marker = 'Copyright 2026 Iblis Lin'      # the header of server/accounts/app.py
        with open(os.path.join(REPO, 'server', 'accounts', 'app.py'), encoding='utf-8') as f:
            self.assertIn(secret_marker, f.read(), 'control: the marker is in the file')
        for path in ('/static/fomantic/../../app.py', '/static/fomantic/%2e%2e/%2e%2e/app.py',
                     '/static/fomantic/..%2f..%2fapp.py', '/static/%2e%2e/app.py',
                     '/static/fomantic/fonts/../../../app.py',
                     '/static/fomantic/%2e%2e%2f%2e%2e%2fapp.py', '/static//etc/passwd',
                     '/static/fomantic/%00', '/static/fomantic/..\\..\\app.py'):
            response = self.client.get(path)
            self.assertIn(response.status_code, (400, 404), path)
            self.assertNotIn(secret_marker, response.text, path)

    def test_a_directory_is_never_listed(self):
        for path in ('/static', '/static/', '/static/fomantic', '/static/fomantic/',
                     '/static/fomantic/fonts', '/static/fomantic/fonts/'):
            # a missing trailing slash is redirected by the framework; the end of it is a 404
            response = self.client.get(path, follow_redirects=True)
            self.assertEqual(response.status_code, 404, path)
            self.assertNotIn('LICENSE-Lato', response.text, path)     # a file no page names
            self.assertNotIn('LatoLatin', response.text, path)

    def test_only_files_that_exist_are_served(self):
        self.assertEqual(self.client.get('/static/fomantic/nothing.css').status_code, 404)
        self.assertEqual(self.client.get('/static/nothing').status_code, 404)

    def test_static_needs_no_sign_in_and_sets_no_cookie(self):
        response = self.browser().get(CSS_URL)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('set-cookie', response.headers)


class VendoredCssTest(unittest.TestCase):
    """The vendored Fomantic CSS must fetch nothing from outside (no CDN, no Google Fonts)."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(STATIC_DIR, 'fomantic.css'), encoding='utf-8') as f:
            cls.css = f.read()

    def test_no_import_and_no_google_fonts(self):
        code = css_without_comments(self.css)
        self.assertIn('.ui.table', code, 'control: the sweep reads the real css')
        self.assertNotIn('@import', code)
        self.assertNotIn('googleapis', self.css.lower())
        self.assertNotIn('gstatic', self.css.lower())

    def test_every_url_is_a_relative_file_that_ships(self):
        code = css_without_comments(self.css)
        urls = [u.strip('\'"') for u in re.findall(r'url\(([^)]*)\)', code)]
        self.assertGreaterEqual(len(urls), 4, 'control: the css names its fonts')
        for ref in urls:
            self.assertTrue(re.fullmatch(r'fonts/[A-Za-z-]+\.woff2', ref), ref)
            self.assertTrue(os.path.isfile(os.path.join(STATIC_DIR, ref)), ref)

    def test_no_absolute_url_outside_comments(self):
        self.assertNotRegex(css_without_comments(self.css), r'https?://|//[a-z]')

    def test_the_licences_ship_with_it(self):
        for name in ('LICENSE-Fomantic-UI.md', 'LICENSE-Lato-OFL.txt'):
            self.assertTrue(os.path.isfile(os.path.join(STATIC_DIR, name)), name)
        with open(os.path.join(REPO, 'LICENSING.md'), encoding='utf-8') as f:
            licensing = f.read()
        # two components (the CSS, the Lato font) in two languages
        self.assertGreaterEqual(licensing.count('server/accounts/static/fomantic/'), 4)


@unittest.skipIf(MISSING, MISSING)
class FomanticPagesTest(AccountsCase):
    def setUp(self):
        super().setUp()
        self.signed_out = self.browser().get('/')
        self.alice = self.sign_in('entra', 'alice')
        self.bob = self.other_browser('entra', 'bob')
        admins_mod.Admins(self.db).grant('entra', 'alice')
        self.created = self.issue(self.alice, 'laptop')
        self.issue(self.alice, 'phone')
        self.keys = self.alice.get('/keys')
        self.admin = self.alice.get('/admin')
        self.bad_name = self.alice.post('/keys', data={'csrf': self.csrf(self.alice), 'name': ' ',
                                                       'expires_days': ''})
        self.not_found = self.alice.get('/nope')
        self.forbidden = self.bob.get('/admin')

    def pages(self):
        return {'landing': self.signed_out, 'keys': self.keys, 'new key': self.created,
                'admin': self.admin, 'error': self.bad_name, 'not found': self.not_found,
                'forbidden': self.forbidden}

    def test_the_pages_are_the_ones_expected(self):
        self.assertEqual([r.status_code for r in self.pages().values()],
                         [200, 200, 200, 200, 400, 404, 403])
        self.assertEqual(len(KEY_RE.findall(self.created.text)), 1)

    def test_csp_allows_only_own_styles_fonts_and_images(self):
        for name, response in self.pages().items():
            self.assertEqual(response.headers['content-security-policy'], CSP, name)
        self.assertEqual(self.client.get(CSS_URL).headers['content-security-policy'], CSP)

    def test_pages_load_only_the_self_hosted_stylesheets(self):
        for name, response in self.pages().items():
            page = Page(response.text)
            links = [attrs for tag, attrs in page.tags if tag == 'link']
            self.assertEqual(links, [{'rel': 'stylesheet', 'href': CSS_URL + '?v=2.9.4'},
                                     {'rel': 'stylesheet',
                                      'href': APP_CSS_URL + '?v=' + accounts_app.SHELL_VERSION}],
                             name)
            for ref in page.references():
                self.assertTrue(ref.startswith('/') and not ref.startswith('//'), (name, ref))
            self.assertNotIn('http://', response.text, name)
            self.assertNotIn('https://', response.text, name)

    def test_pages_have_no_script_no_inline_style_no_font_cdn(self):
        for name, response in self.pages().items():
            page = Page(response.text)
            self.assertEqual([t for t, _ in page.tags if t in ('script', 'style', 'iframe',
                                                                 'object', 'embed')], [], name)
            self.assertEqual([a for _, a in page.tags if 'style' in a], [], name)
            self.assertEqual([a for _, a in page.tags if any(k.startswith('on') for k in a)],
                             [], name)
            self.assertNotIn('googleapis', response.text, name)

    def active_items(self, response):
        """The menu items marked active, as (href, label text) of the page's vertical menu."""
        text = response.text
        found = re.findall(r'<a class="active item" href="([^"]*)" aria-current="page">'
                           r'<span class="app-icon [^"]*" aria-hidden="true"></span>'
                           r'<span>([^<]*)</span></a>', text)
        self.assertEqual(len(Page(text).with_classes('active', 'item')), len(found), text)
        return found

    def test_every_page_has_the_light_vertical_menu_and_a_header(self):
        for name, response in self.pages().items():
            page = Page(response.text)
            menus = page.with_classes('ui', 'vertical', 'menu', tag='nav')
            self.assertEqual(len(menus), 1, name)
            self.assertNotIn('inverted', menus[0][1]['class'].split(), name)
            self.assertTrue(page.with_classes('app-pane', tag='main'), name)
            self.assertTrue(page.with_classes('ui', 'header'), name)
            # no top bar any more
            self.assertEqual(page.with_classes('ui', 'inverted', 'menu'), [], name)
            self.assertEqual(page.with_classes('ui', 'container'), [], name)

    def test_the_menu_marks_the_active_item_of_each_page(self):
        self.assertEqual(self.active_items(self.keys), [('/keys', 'Keys')])
        self.assertEqual(self.active_items(self.created), [('/keys', 'Keys')])
        self.assertEqual(self.active_items(self.bad_name), [('/keys', 'Keys')])
        self.assertEqual(self.active_items(self.admin), [('/admin', 'Admin')])
        # a message and the signed-out landing page belong to no menu item
        for response in (self.signed_out, self.not_found, self.forbidden):
            self.assertEqual(self.active_items(response), [])
        self.assertEqual(self.active_items(self.bob.get('/keys')), [('/keys', 'Keys')])

    def test_signed_in_menu_has_sign_out_last_and_admin_only_for_admins(self):
        for name, response in (('keys', self.keys), ('admin', self.admin)):
            self.assertIn('action="/logout"', response.text, name)
            self.assertIn('href="/admin"', response.text, name)
            # Keys, Admin, then Sign out, the last thing in the menu
            order = [response.text.index(m) for m in ('href="/keys"', 'href="/admin"',
                                                      'action="/logout"')]
            self.assertEqual(order, sorted(order), name)
            menu = response.text.split('<nav', 1)[1].split('</nav>', 1)[0]
            self.assertTrue(menu.rstrip().endswith('</form>'), name)
        bob_keys = self.bob.get('/keys').text
        self.assertNotIn('href="/admin"', bob_keys)
        self.assertIn('action="/logout"', bob_keys)
        self.assertNotIn('action="/logout"', self.signed_out.text)

    def test_sign_out_is_a_post_form_button_styled_as_a_menu_item_with_csrf(self):
        page = Page(self.keys.text)
        forms = page.with_classes('app-signout', tag='form')
        self.assertEqual([f['method'] for _, f in forms], ['post'])
        self.assertEqual(forms[0][1]['action'], '/logout')
        self.assertEqual(len(page.with_classes('item', tag='button')), 1)
        self.assertIn('name="csrf" value="%s"' % self.csrf(self.alice), self.keys.text)

    def test_landing_menu_offers_only_the_sign_in_providers(self):
        page = Page(self.signed_out.text)
        links = page.with_classes('item', tag='a')
        # ... and the language switch (tests/test_accounts_i18n.py)
        self.assertEqual(sorted(a['href'] for _, a in links),
                         ['/language/zh_TW?page=home', '/login/corp', '/login/entra',
                          '/login/gitlab'])
        self.assertEqual(page.with_classes('item', tag='button'), [])
        self.assertEqual(page.with_classes('item', tag='form'), [])

    def test_icons_and_logo_are_served_images_of_this_service(self):
        for url, kind in (('/static/icons/key.svg', 'image/svg+xml'),
                          ('/static/icons/shield-check.svg', 'image/svg+xml'),
                          ('/static/icons/sign-in.svg', 'image/svg+xml'),
                          ('/static/icons/sign-out.svg', 'image/svg+xml'),
                          ('/static/app/whispernib-logo.png', 'image/png')):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertEqual(response.headers['content-type'], kind, url)
        css = css_without_comments(self.client.get(APP_CSS_URL).text)
        urls = re.findall(r'url\(([^)]*)\)', css)
        self.assertGreaterEqual(len(urls), 4, 'control: the shell css names its icons')
        for ref in urls:
            self.assertRegex(ref, r'^\.\./icons/[a-z-]+\.svg$')
            self.assertEqual(self.client.get('/static/app/' + ref).status_code, 200, ref)
        self.assertNotRegex(css, r'@import|https?://|//[a-z]')
        self.assertTrue(os.path.isfile(os.path.join(STATIC_DIR, '..', 'icons',
                                                    'LICENSE-Phosphor-MIT.txt')))

    # The root font size per viewport width (CSS px), as app.css states it in its header table.
    ROOT_SIZES = {None: 17.33, ('max', 767): 16, ('min', 1920): 18.67, ('min', 2560): 22.67,
                  ('min', 3200): 28}

    def shell_css(self):
        return css_without_comments(self.client.get(APP_CSS_URL).text)

    def test_shell_css_sizes_are_rem_except_the_root_and_hairline_borders(self):
        css = self.shell_css()
        # the root declarations, bare and inside the @media blocks that change them
        roots = re.findall(r'(?:@media \((m(?:ax|in))-width: (\d+)px\) \{ )?html \{ font-size: '
                           r'([\d.]+)px; \}', css)
        found = {((kind, int(width)) if kind else None): float(size)
                 for kind, width, size in roots}
        self.assertEqual(found, self.ROOT_SIZES)
        rest = re.sub(r'(?:@media \(m(?:ax|in)-width: \d+px\) \{ )?html \{ font-size: [\d.]+px; \}'
                      r'(?: \})?', '', css)
        rest = re.sub(r'@media \([^)]*\)', '@media', rest)      # the conditions are not lengths
        self.assertIn('rem', rest, 'control: the stylesheet still has rem lengths left to scan')
        declarations = re.findall(r'([a-z-]+)\s*:\s*([^;{}]*\d\s*px[^;{}]*)', rest)
        self.assertGreaterEqual(len(declarations), 5, 'control: the hairline borders are found')
        for prop, value in declarations:
            # the only px left: a 1px hairline border (never thinner than a device pixel)
            self.assertTrue(prop.startswith('border') and re.search(r'(?<![\d.])1px\b', value)
                            and not re.search(r'(?<![\d.])(?!1px)[\d.]+px', value),
                            '%s: %s' % (prop, value))

    def test_shell_root_follows_media_queries_and_has_a_max_page_width(self):
        css = self.shell_css()
        for kind, width in (k for k in self.ROOT_SIZES if k):
            self.assertIn('@media (%s-width: %dpx) { html { font-size:' % (kind, width), css)
        self.assertRegex(css, r'\.app-shell \{[^}]*max-width: 78rem;')
        self.assertRegex(css, r'body \{ font-size: 1rem; \}')    # Fomantic's body is 14px

    def test_logo_is_sharp_up_to_device_pixel_ratio_3(self):
        css = self.shell_css()
        brand = re.search(r'\.app-brand \{[^}]*font-size: ([\d.]+)em', css)
        logo = re.search(r'\.app-brand img \{ width: ([\d.]+)em; height: ([\d.]+)em;', css)
        self.assertTrue(brand and logo, 'control: both rules are found')
        self.assertEqual(logo.group(1), logo.group(2))
        biggest = float(brand.group(1)) * float(logo.group(1)) * max(self.ROOT_SIZES.values())
        png = self.client.get('/static/app/whispernib-logo.png').content
        side = int.from_bytes(png[16:20], 'big')                 # the PNG header's width
        self.assertEqual(side, int.from_bytes(png[20:24], 'big'))
        self.assertGreaterEqual(side, 256)
        self.assertLessEqual(biggest * 3, side, 'a device pixel per source pixel at DPR 3')
        for name, response in self.pages().items():
            img = Page(response.text).with_classes(tag='img')
            self.assertTrue(img, name)
            for _, attrs in img:                                  # the size is the CSS's, in rem
                self.assertFalse({'width', 'height'} & set(attrs), name)

    def test_keys_page_is_a_fomantic_table_and_form(self):
        page = Page(self.keys.text)
        self.assertTrue(page.with_classes('ui', 'table', 'compact', 'celled', 'striped',
                                          tag='table'))
        self.assertTrue(page.with_classes('ui', 'form', tag='form'))
        self.assertTrue(page.with_classes('ui', 'primary', 'button'))
        self.assertTrue(page.with_classes('ui', 'dividing', 'header'))
        for name in ('laptop', 'phone'):
            self.assertIn(name, self.keys.text)
        # the create form, one revoke form per key and the sign-out form
        self.assertEqual(self.keys.text.count('name="csrf"'), 4)

    def expiry_input(self, text):
        """(the field's class set, its label, the input's attributes) on a keys page."""
        field = re.search(r'<div class="([^"]*)">\s*<label>([^<]*)</label>\s*'
                          r'<input name="expires_days"([^>]*)>', text)
        self.assertIsNotNone(field, text)
        return set(field.group(1).split()), field.group(2), field.group(3)

    def test_expiry_field_follows_the_configured_limit(self):
        classes, label, attrs = self.expiry_input(self.keys.text)       # the default limit, 90 days
        self.assertEqual((classes, label), ({'required', 'field'}, 'Expires after (days, 1–90)'))
        self.assertIn(' required', attrs)
        self.assertNotIn('never', self.keys.text.split('Create a key')[1].split('<button')[0])
        # a limit above the service's own 3650-day ceiling shows the ceiling
        client = self.sign_in('entra', 'carol', client=self.browser(max_key_days=9999))
        self.assertEqual(self.expiry_input(client.get('/keys').text)[1],
                         'Expires after (days, 1–3650)')

    def test_expiry_field_without_a_limit_may_be_empty(self):
        client = self.sign_in('entra', 'dave', client=self.browser(max_key_days=0))
        classes, label, attrs = self.expiry_input(client.get('/keys').text)
        self.assertEqual((classes, label), ({'field'}, 'Expires after (days, empty for never)'))
        self.assertNotIn('required', attrs)
        self.assertEqual(self.issue(client, 'forever', expires_days='').status_code, 200)

    def test_new_key_is_one_positive_message_shown_once(self):
        page = Page(self.created.text)
        self.assertEqual(len(page.with_classes('ui', 'positive', 'message')), 1)
        key = KEY_RE.search(self.created.text).group(0)
        self.assertEqual(self.created.text.count(key), 1)
        self.assertEqual(KEY_RE.findall(self.alice.get('/keys').text), [])

    def test_errors_are_a_negative_message(self):
        self.assertEqual(len(Page(self.bad_name.text).with_classes('ui', 'negative',
                                                                   'message')), 1)
        self.assertEqual(Page(self.keys.text).with_classes('ui', 'negative', 'message'), [])

    def test_admin_page_has_only_fomantic_tables(self):
        # the usage summary, the ranking and the models (#46), then the keys and the audit log
        tables = Page(self.admin.text).with_classes('ui', 'table', 'compact', 'celled',
                                                    'striped', tag='table')
        self.assertEqual(len(tables), 5)
        self.assertEqual(self.admin.text.count('<table'), 5)

    def test_the_hand_written_style_block_is_gone(self):
        with open(os.path.join(REPO, 'server', 'accounts', 'templates', 'base.html'),
                  encoding='utf-8') as f:
            base = f.read()
        self.assertNotIn('<style', base)
        self.assertNotIn('unsafe-inline', accounts_app.SECURITY_HEADERS['Content-Security-Policy'])
