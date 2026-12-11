# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's endpoints for the app's browser sign-in (server/accounts/app.py, #48 tasks
S4 and S5; docs/superpowers/specs/2026-12-11-app-sign-in-design.md): /app/authorize, the consent
page, /app/authorize/confirm, then /app/token and /app/revoke.

The browser is a TestClient (see tests/test_accounts.py, whose fixtures this module builds on);
the identity provider is the in-process fake. No host, secret or tenant here is real, and every
secret in a test is a sentinel: nothing a test generates may reach a log or an audit row.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_accounts_app_sign_in -v
"""
import os
import sqlite3
import sys
import unittest
import urllib.parse
from contextlib import closing

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests import test_accounts as base  # noqa: E402  (skips itself when the dependencies are missing)

MISSING = base.MISSING
if not MISSING:
    from accounts import app as accounts_app
    from accounts import app_codes, oidc
    from accounts import session as session_mod

REDIRECT = 'http://127.0.0.1:49152/callback'
STATE = 'S' * 32
VERIFIER = 'v' * 64
COOKIE = base.COOKIE


@unittest.skipIf(MISSING, MISSING)
class LoopbackRedirectTest(unittest.TestCase):
    def test_the_loopback_forms_are_accepted(self):
        for good in ('http://127.0.0.1:49152/callback', 'http://127.0.0.1:1024/callback',
                     'http://127.0.0.1:65535/callback', 'http://[::1]:49152/callback'):
            with self.subTest(uri=good):
                self.assertTrue(accounts_app.loopback_redirect_ok(good))

    def test_everything_else_is_refused(self):
        for bad in ('http://localhost:49152/callback', 'https://127.0.0.1:49152/callback',
                    'http://127.0.0.1:49152/cb', 'http://127.0.0.1:49152/callback/',
                    'http://127.0.0.1:49152/Callback', 'http://127.0.0.1:49152/callback?x=1',
                    'http://127.0.0.1:49152/callback?', 'http://127.0.0.1:49152/callback#f',
                    'http://user@127.0.0.1:49152/callback',
                    'http://127.0.0.1:49152@evil.test/callback',
                    'http://127.0.0.1:1023/callback', 'http://127.0.0.1:80/callback',
                    'http://127.0.0.1:65536/callback', 'http://127.0.0.1:049152/callback',
                    'http://127.0.0.1:+49152/callback', 'http://127.0.0.1/callback',
                    'http://127.0.0.1:/callback', 'http://127.0.0.1:49152',
                    'http://127.0.0.1.nip.io:49152/callback', 'http://127.1:49152/callback',
                    'http://0.0.0.0:49152/callback', 'http://[::ffff:127.0.0.1]:49152/callback',
                    'http://[::2]:49152/callback', '//127.0.0.1:49152/callback',
                    ' http://127.0.0.1:49152/callback', 'http://127.0.0.1:49152/callback ',
                    'http://127.0.0.1:49152/callback\n', 'http://127.0.0.1:49152/call\nback',
                    'HTTP://127.0.0.1:49152/callback', 'http://127.0.0.1:49152/callback%00',
                    '', None, 5, ['http://127.0.0.1:49152/callback']):
            with self.subTest(uri=bad):
                self.assertFalse(accounts_app.loopback_redirect_ok(bad))


@unittest.skipIf(MISSING, MISSING)
class AppCase(base.AccountsCase):
    """Helpers for driving the app's side of the flow with the browser."""

    def params(self, **over):
        values = {'redirect_uri': REDIRECT, 'state': STATE,
                  'code_challenge': oidc.pkce_challenge(VERIFIER),
                  'code_challenge_method': 'S256', 'device_name': 'DESKTOP-01'}
        values.update(over)
        return {k: v for k, v in values.items() if v is not None}

    def authorize(self, client=None, **over):
        return (client or self.client).get('/app/authorize', params=self.params(**over))

    def app_sign_in(self, provider='entra', sub='alice', client=None, **over):
        """The app's browser visit, signed out: authorize, the provider, the callback. Returns
        the client, now on the way to the consent page."""
        client = client or self.client
        response = self.authorize(client, **over)
        self.assertEqual(response.status_code, 200, response.text)
        done = self.callback(provider, sub, client)
        self.assertEqual((done.status_code, done.headers['location']), (303, '/app/consent'))
        return client

    def consent_page(self, client=None):
        return (client or self.client).get('/app/consent')

    def confirm(self, client=None, decision='allow', csrf=None, **form):
        client = client or self.client
        data = {'csrf': base.csrf_of(self.consent_page(client).text) if csrf is None else csrf,
                'decision': decision, **form}
        return client.post('/app/authorize/confirm', data=data)

    def cookie_session(self, client=None):
        raw = (client or self.client).cookies.get(COOKIE)
        return session_mod.Signer(b'k' * 40).loads(raw) if raw else None

    def codes_in_db(self):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute('SELECT COUNT(*) FROM app_codes').fetchone()[0]

    def redirect_query(self, response):
        location = response.headers['location']
        self.assertTrue(location.startswith(REDIRECT + '?'), location)
        return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))


class AuthorizeTest(AppCase):
    def assertRefused(self, response, what=''):
        self.assertEqual(response.status_code, 400, what)
        self.assertNotIn('location', response.headers, what)
        self.assertNotIn('set-cookie', response.headers, what)     # nothing was started
        self.assertEqual(self.codes_in_db(), 0, what)

    def test_a_redirect_uri_that_is_not_the_loopback_callback_is_refused(self):
        for bad in ('http://localhost:49152/callback', 'https://127.0.0.1:49152/callback',
                    'http://127.0.0.1:49152/other', 'http://127.0.0.1:49152/callback?x=1',
                    'http://127.0.0.1:49152/callback#frag', 'http://u@127.0.0.1:49152/callback',
                    'http://127.0.0.1:1023/callback', 'http://127.0.0.1.nip.io:49152/callback',
                    'https://evil.example.test/callback', '', 'javascript:alert(1)'):
            with self.subTest(redirect_uri=bad):
                self.assertRefused(self.authorize(redirect_uri=bad), bad)

    def test_the_ipv6_loopback_is_accepted(self):
        response = self.authorize(redirect_uri='http://[::1]:49152/callback')
        self.assertEqual(response.status_code, 200)

    def test_a_missing_redirect_uri_is_refused(self):
        self.assertRefused(self.authorize(redirect_uri=None))

    def test_only_s256_is_accepted(self):
        for method in ('plain', 's256', 'S512', '', None):
            with self.subTest(method=method):
                self.assertRefused(self.authorize(code_challenge_method=method), repr(method))

    def test_a_challenge_must_be_43_base64url_characters(self):
        good = oidc.pkce_challenge(VERIFIER)
        for bad in (good[:-1], good + 'A', good[:-1] + '=', good[:-1] + '+', good[:-1] + ' ',
                    '', None, VERIFIER, 'é' * 43):
            with self.subTest(challenge=bad):
                self.assertRefused(self.authorize(code_challenge=bad), repr(bad))

    def test_state_must_be_16_to_128_plain_characters(self):
        for bad in ('s' * 15, 's' * 129, '', None, 's' * 15 + '\n', 'state with spaces ok?',
                    's' * 15 + '\x00', 'é' * 16):
            with self.subTest(state=bad):
                self.assertRefused(self.authorize(state=bad), repr(bad))
        for good in ('s' * 16, 's' * 128, 'AbC-_.~' * 4):
            with self.subTest(state=good):
                self.assertEqual(self.authorize(state=good).status_code, 200)

    def test_the_device_name_must_be_printable_and_short(self):
        for bad in ('x' * 101, 'tab\there', 'line\nbreak', 'nul\x00', 'bell\x07'):
            with self.subTest(device=bad):
                self.assertRefused(self.authorize(device_name=bad), repr(bad))
        for good in ('x' * 100, 'Iblis’s laptop (小筆電)', 'DESKTOP-01'):
            with self.subTest(device=good):
                self.assertEqual(self.authorize(device_name=good).status_code, 200)

    def test_a_missing_or_blank_device_name_gets_a_neutral_one(self):
        for blank in (None, '', '   '):
            client = self.browser()
            self.assertEqual(self.authorize(client, device_name=blank).status_code, 200)
            self.assertEqual(self.cookie_session(client)['app']['device'], 'unknown device')

    def test_a_repeated_parameter_is_refused(self):
        query = urllib.parse.urlencode(self.params()) + '&redirect_uri=' + urllib.parse.quote(
            'http://127.0.0.1:49153/callback')
        self.assertRefused(self.client.get('/app/authorize?' + query))
        query = urllib.parse.urlencode(self.params()) + '&state=' + 'T' * 32
        self.assertRefused(self.client.get('/app/authorize?' + query))

    def test_the_error_page_does_not_echo_the_request(self):
        response = self.authorize(redirect_uri='http://evil.example.test/callback',
                                  state='SENTINEL-STATE-0123456789', device_name='x' * 101)
        self.assertEqual(response.status_code, 400)
        for text in ('evil.example.test', 'SENTINEL-STATE'):
            self.assertNotIn(text, response.text)

    def test_signed_out_it_offers_the_providers_and_puts_nothing_in_a_url(self):
        response = self.authorize()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('location', response.headers)
        for provider in ('entra', 'corp', 'gitlab'):
            self.assertIn('/login/%s' % provider, response.text)
        for secret in (STATE, oidc.pkce_challenge(VERIFIER), '49152'):
            self.assertNotIn(secret, response.text)
        app = self.cookie_session()['app']
        self.assertEqual((app['redirect_uri'], app['state'], app['device']),
                         (REDIRECT, STATE, 'DESKTOP-01'))
        self.assertEqual(app['challenge'], oidc.pkce_challenge(VERIFIER))
        self.assertEqual(app['exp'], base.NOON + accounts_app.LOGIN_TTL_S)
        self.assertNotIn('user', self.cookie_session())

    def test_after_the_provider_the_callback_goes_to_the_consent_page_not_to_keys(self):
        self.app_sign_in()                          # asserts the 303 to /app/consent
        self.assertEqual(self.consent_page().status_code, 200)
        self.assertEqual(self.client.get('/keys').status_code, 200)    # and it is a real session
        self.assertEqual(self.cookie_session()['app']['state'], STATE)

    def test_without_an_app_transaction_the_callback_still_goes_to_keys(self):
        self.sign_in()                              # asserts the 303 to /keys
        self.assertNotIn('app', self.cookie_session())

    def test_a_stale_transaction_is_not_carried_through_the_callback(self):
        self.authorize()
        self.clock.now += accounts_app.LOGIN_TTL_S + 1
        self.sign_in()                              # the login itself is a fresh one
        self.assertNotIn('app', self.cookie_session())

    def test_signed_in_it_goes_straight_to_the_consent_page(self):
        self.sign_in()
        response = self.authorize()
        self.assertEqual((response.status_code, response.headers['location']),
                         (303, '/app/consent'))
        self.assertEqual(self.consent_page().status_code, 200)

    def test_a_second_authorize_replaces_the_first_transaction(self):
        self.authorize(state='A' * 32)
        self.authorize(state='B' * 32)
        self.assertEqual(self.cookie_session()['app']['state'], 'B' * 32)

    def test_a_gate_refusal_ends_in_403_and_no_code_is_issued(self):
        self.authorize()
        response = self.callback('corp', 'mallory', claims={
            'sub': 'mallory', 'tid': base.TENANT, 'groups': ['some-other-group']})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.consent_page().status_code, 303)       # not signed in: back to /
        self.assertEqual(self.codes_in_db(), 0)
        self.assertNotIn('user', self.cookie_session() or {})


class ConsentTest(AppCase):
    def test_it_needs_a_sign_in_and_a_transaction(self):
        self.assertEqual(self.consent_page().status_code, 303)       # signed out
        self.sign_in()
        self.assertEqual(self.consent_page().status_code, 400)       # signed in, nothing to approve

    def test_it_shows_the_device_the_port_and_the_lifetime_and_has_a_csrf_token(self):
        self.app_sign_in(device_name='DESKTOP-01')
        page = self.consent_page().text
        self.assertIn('DESKTOP-01', page)
        self.assertIn('49152', page)
        self.assertIn('180 days', page)                              # app_key_lifetime_days
        self.assertIn('action="/app/authorize/confirm"', page)
        self.assertEqual(len(base.csrf_of(page)), 43)
        for label in ('>Allow<', '>Cancel<'):
            self.assertIn(label, page)
        self.assertRegex(page, r'name="decision" value="allow"')
        self.assertRegex(page, r'name="decision" value="cancel"')

    def test_the_lifetime_follows_an_explicit_cap(self):
        client = self.browser(max_key_days=30)
        self.app_sign_in(client=client)
        self.assertIn('30 days', self.consent_page(client).text)

    def test_the_device_name_is_html_escaped(self):
        self.app_sign_in(device_name='<script>alert(1)</script>"x')
        page = self.consent_page().text
        self.assertNotIn('<script>alert', page)
        self.assertIn('&lt;script&gt;', page)

    def test_the_page_allows_the_redirect_back_to_the_apps_port_and_nothing_else(self):
        # Chromium checks `form-action` against the redirect a form POST is answered with
        self.app_sign_in()
        policy = self.consent_page().headers['content-security-policy']
        self.assertIn("form-action 'self' http://127.0.0.1:49152;", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn('unsafe-inline', policy)
        # every other page keeps `form-action 'self'` only
        self.assertIn("form-action 'self'; frame-ancestors", self.client.get('/keys').headers[
            'content-security-policy'])

    def test_the_page_names_the_ipv6_loopback_origin_with_brackets(self):
        self.app_sign_in(redirect_uri='http://[::1]:49152/callback')
        policy = self.consent_page().headers['content-security-policy']
        self.assertIn("form-action 'self' http://[::1]:49152;", policy)

    def test_a_stale_transaction_is_refused(self):
        self.app_sign_in()
        self.clock.now += accounts_app.LOGIN_TTL_S + 1
        self.assertEqual(self.consent_page().status_code, 400)


class ConfirmTest(AppCase):
    def test_without_csrf_it_is_403_and_issues_nothing(self):
        self.app_sign_in()
        for csrf in ('', 'wrong', None):
            data = {'decision': 'allow'}
            if csrf is not None:
                data['csrf'] = csrf
            response = self.client.post('/app/authorize/confirm', data=data)
            self.assertEqual(response.status_code, 403, repr(csrf))
        self.assertEqual(self.codes_in_db(), 0)
        self.assertEqual(self.consent_page().status_code, 200)       # the transaction survives

    def test_signed_out_it_does_not_issue(self):
        self.authorize()
        response = self.client.post('/app/authorize/confirm',
                                    data={'csrf': 'x', 'decision': 'allow'})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.codes_in_db(), 0)

    def test_without_a_transaction_it_is_400(self):
        self.sign_in()
        response = self.client.post('/app/authorize/confirm', data={
            'csrf': self.csrf(self.client), 'decision': 'allow'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.codes_in_db(), 0)

    def test_a_transaction_older_than_the_login_window_is_400(self):
        self.app_sign_in()
        token = base.csrf_of(self.consent_page().text)
        self.clock.now += accounts_app.LOGIN_TTL_S + 1
        response = self.client.post('/app/authorize/confirm', data={
            'csrf': token, 'decision': 'allow'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.codes_in_db(), 0)

    def test_allow_sends_the_browser_back_with_a_code_and_the_original_state(self):
        self.app_sign_in()
        response = self.confirm()
        self.assertEqual(response.status_code, 303)
        query = self.redirect_query(response)
        self.assertEqual(set(query), {'code', 'state'})
        self.assertEqual(query['state'], STATE)
        self.assertGreaterEqual(len(query['code']), 43)
        # the code is real and redeemable by whoever holds the verifier, and is nobody else's
        grant = app_codes.AppCodes(self.db, clock=self.clock).redeem(
            query['code'], VERIFIER, REDIRECT)
        self.assertEqual((grant.owner, grant.device_name), (('entra', 'alice'), 'DESKTOP-01'))
        self.assertIn('no-store', response.headers['cache-control'])
        self.assertEqual(response.headers['referrer-policy'], 'no-referrer')

    def test_the_transaction_is_used_up(self):
        self.app_sign_in()
        token = base.csrf_of(self.consent_page().text)
        self.assertEqual(self.confirm(csrf=token).status_code, 303)
        self.assertNotIn('app', self.cookie_session())               # gone from the cookie
        self.assertEqual(self.consent_page().status_code, 400)
        again = self.client.post('/app/authorize/confirm', data={'csrf': token,
                                                                  'decision': 'allow'})
        self.assertEqual(again.status_code, 400)
        self.assertEqual(self.codes_in_db(), 1)                      # still only the first

    def test_cancel_answers_access_denied_with_the_state_and_no_code(self):
        self.app_sign_in()
        response = self.confirm(decision='cancel')
        self.assertEqual(response.status_code, 303)
        location = response.headers['location']
        self.assertTrue(location.startswith(REDIRECT + '?'), location)
        self.assertEqual(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query)),
                         {'error': 'access_denied', 'state': STATE})
        self.assertEqual(self.codes_in_db(), 0)
        self.assertNotIn('app', self.cookie_session())

    def test_an_unknown_decision_issues_nothing(self):
        self.app_sign_in()
        for decision in ('', 'ALLOW', 'yes', None):
            data = {'csrf': base.csrf_of(self.consent_page().text)}
            if decision is not None:
                data['decision'] = decision
            response = self.client.post('/app/authorize/confirm', data=data)
            self.assertEqual(response.status_code, 400, repr(decision))
        self.assertEqual(self.codes_in_db(), 0)

    def test_the_person_may_rename_the_device(self):
        self.app_sign_in()
        query = self.redirect_query(self.confirm(device_name='  Kitchen laptop  '))
        grant = app_codes.AppCodes(self.db, clock=self.clock).redeem(
            query['code'], VERIFIER, REDIRECT)
        self.assertEqual(grant.device_name, 'Kitchen laptop')

    def test_a_bad_new_device_name_shows_the_page_again_and_keeps_the_transaction(self):
        self.app_sign_in()
        for bad in ('x' * 101, 'tab\there', '   '):
            response = self.confirm(device_name=bad)
            self.assertEqual(response.status_code, 400, repr(bad))
            self.assertNotIn('location', response.headers)
        self.assertEqual(self.codes_in_db(), 0)
        self.assertEqual(self.consent_page().status_code, 200)
        self.assertEqual(self.confirm().status_code, 303)            # and it still works

    def test_the_issued_code_is_audited_without_the_code(self):
        self.app_sign_in()
        query = self.redirect_query(self.confirm())
        rows = self.audit('app_code_issued')
        self.assertEqual([(r.actor, r.target, r.detail) for r in rows],
                         [('entra:alice', 'app', {'device': 'DESKTOP-01', 'port': 49152})])
        self.assertNotIn(query['code'], repr(self.accounting.audit_rows()))

    def test_cancel_is_not_audited_as_an_issued_code(self):
        self.app_sign_in()
        self.confirm(decision='cancel')
        self.assertEqual(self.audit('app_code_issued'), [])

    def test_an_expired_code_row_is_purged_when_another_is_issued(self):
        self.app_sign_in()
        self.confirm()
        self.clock.now += 3 * 86400
        client = self.browser()
        self.app_sign_in(client=client, sub='bob')
        self.confirm(client)
        self.assertEqual(self.codes_in_db(), 1)


if __name__ == '__main__':
    unittest.main()
