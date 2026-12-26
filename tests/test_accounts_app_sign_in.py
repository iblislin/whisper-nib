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
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import unittest
import urllib.parse
from contextlib import closing
from unittest import mock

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

def txn_of(page):
    """The transaction id the consent form carries (see ConsentSwapTest)."""
    return re.search(r'name="txn" value="([^"]+)"', page).group(1)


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
        if response.status_code == 303:             # already signed in: straight to consent
            self.assertEqual(response.headers['location'], '/app/consent')
            return client
        self.assertEqual(response.status_code, 200, response.text)
        done = self.callback(provider, sub, client)
        self.assertEqual((done.status_code, done.headers['location']), (303, '/app/consent'))
        return client

    def consent_page(self, client=None):
        return (client or self.client).get('/app/consent')

    def consent_form(self, client=None):
        """The hidden fields of the consent form as the page the browser shows carries them."""
        page = self.consent_page(client).text
        return {'csrf': base.csrf_of(page), 'txn': txn_of(page)}

    def confirm(self, client=None, decision='allow', csrf=None, **form):
        client = client or self.client
        data = {**self.consent_form(client), 'decision': decision, **form}
        if csrf is not None:
            data['csrf'] = csrf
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
        form = self.consent_form()
        self.clock.now += accounts_app.LOGIN_TTL_S + 1
        response = self.client.post('/app/authorize/confirm', data={**form, 'decision': 'allow'})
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
        form = self.consent_form()
        self.assertEqual(self.confirm().status_code, 303)
        self.assertNotIn('app', self.cookie_session())               # gone from the cookie
        self.assertEqual(self.consent_page().status_code, 400)
        again = self.client.post('/app/authorize/confirm', data={**form, 'decision': 'allow'})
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
            data = self.consent_form()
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


class ConsentSwapTest(AppCase):
    """What the person approves is what the page showed them. A second /app/authorize in the
    same browser (another tab, a page that opens the link) replaces the transaction in the
    session cookie; a click on the page that was already open must not approve the replacement."""

    @property
    def EVIL(self):          # (built when used: `oidc` is not imported where the server's
        #                     dependencies are missing, and this module must still import there)
        return {'redirect_uri': 'http://127.0.0.1:50000/callback', 'state': 'E' * 32,
                'device_name': 'Evil laptop',
                'code_challenge': oidc.pkce_challenge('e' * 64)}

    def test_the_form_carries_a_transaction_id_that_differs_between_requests(self):
        self.app_sign_in()
        first = txn_of(self.consent_page().text)
        self.assertGreaterEqual(len(first), 16)
        self.assertEqual(txn_of(self.consent_page().text), first)       # stable for one request
        self.authorize()
        self.assertNotEqual(txn_of(self.consent_page().text), first)

    def test_a_second_authorize_between_the_page_and_the_click_cannot_swap_the_transaction(self):
        self.app_sign_in(device_name='DESKTOP-01')
        shown = self.consent_form()                                 # what the person was shown
        self.authorize(**self.EVIL)                                 # then another request lands
        response = self.client.post('/app/authorize/confirm', data={**shown, 'decision': 'allow'})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('location', response.headers)
        self.assertEqual(self.codes_in_db(), 0)
        self.assertEqual(self.audit('app_code_issued'), [])

    def test_cancel_is_held_to_the_same_rule(self):
        self.app_sign_in()
        shown = self.consent_form()
        self.authorize(**self.EVIL)
        response = self.client.post('/app/authorize/confirm', data={**shown, 'decision': 'cancel'})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('location', response.headers)
        self.assertEqual(self.consent_page().status_code, 200)       # the new request is untouched

    def test_what_the_person_sees_next_is_the_new_request_and_only_that_one_is_approved(self):
        self.app_sign_in()
        self.authorize(**self.EVIL)
        page = self.consent_page().text
        self.assertIn('Evil laptop', page)
        self.assertIn('50000', page)
        response = self.confirm()
        location = response.headers['location']
        self.assertTrue(location.startswith('http://127.0.0.1:50000/callback?'), location)

    def test_a_replacement_is_announced_on_the_page(self):
        self.app_sign_in()
        self.assertNotIn('replaced', self.consent_page().text)          # nothing was replaced
        self.authorize(**self.EVIL)
        page = self.consent_page().text
        self.assertIn('replaced an earlier request', page)
        self.assertIn('ui warning message', page)

    def test_a_request_after_the_earlier_one_expired_replaces_nothing(self):
        self.app_sign_in()
        self.clock.now += accounts_app.LOGIN_TTL_S + 1
        self.sign_in()                                              # a fresh sign-in
        self.authorize(**self.EVIL)
        self.assertNotIn('replaced', self.consent_page().text)

    def test_a_missing_or_wrong_transaction_id_is_refused(self):
        self.app_sign_in()
        good = self.consent_form()
        for txn in (None, '', 'wrong', good['txn'] + 'x', good['txn'][:-1], good['txn'].upper()):
            data = {'csrf': good['csrf'], 'decision': 'allow'}
            if txn is not None:
                data['txn'] = txn
            with self.subTest(txn=txn):
                self.assertEqual(self.client.post('/app/authorize/confirm', data=data).status_code,
                                 400)
        self.assertEqual(self.codes_in_db(), 0)
        self.assertEqual(self.confirm().status_code, 303)           # the right one still works

    def test_the_id_is_not_the_csrf_token_or_anything_a_url_carries(self):
        self.app_sign_in()
        page = self.consent_page().text
        self.assertNotEqual(txn_of(page), base.csrf_of(page))
        self.assertNotIn(txn_of(page), self.authorize().headers.get('location', ''))

    def test_a_rejected_new_device_name_keeps_the_same_id_on_the_page_shown_again(self):
        self.app_sign_in()
        shown = self.consent_form()
        response = self.client.post('/app/authorize/confirm', data={
            **shown, 'decision': 'allow', 'device_name': 'x' * 101})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(txn_of(response.text), shown['txn'])


# ---- S5: /app/token and /app/revoke -----------------------------------------------------------

INVALID = {'error': 'invalid_grant'}


class TokenCase(AppCase):
    """The app's side: it holds the verifier, has no cookie, and talks to the service itself."""

    def setUp(self):
        super().setUp()
        self.app_client = self.browser()          # a different client: no session, no cookie

    def get_code(self, client=None, sub='alice', **over):
        """The browser part of the flow, ending at the code the redirect carries."""
        client = client or self.browser()
        self.app_sign_in(client=client, sub=sub, **over)
        response = self.confirm(client)
        self.assertEqual(response.status_code, 303, response.text)
        return self.redirect_query(response)['code']

    def token(self, code, verifier=VERIFIER, redirect_uri=REDIRECT, grant_type='authorization_code',
              client=None, **extra):
        data = {'grant_type': grant_type, 'code': code, 'code_verifier': verifier,
                'redirect_uri': redirect_uri, **extra}
        return (client or self.app_client).post('/app/token', data=data)

    def key_of(self, response):
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['key']


class TokenTest(TokenCase):
    def test_a_full_flow_returns_the_key_once_in_the_body(self):
        response = self.token(self.get_code())
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(set(body), {'key', 'key_id', 'prefix', 'expires'})
        self.assertRegex(body['key'], r'^wn_[A-Za-z0-9_-]{43}$')
        self.assertIn('no-store', response.headers['cache-control'])
        self.assertTrue(response.headers['content-type'].startswith('application/json'))
        record = self.store.lookup(body['key'])           # the key works
        self.assertEqual((record.id, record.owner_provider, record.owner_subject),
                         (body['key_id'], 'entra', 'alice'))
        self.assertEqual(body['prefix'], record.display_prefix)
        self.assertEqual(body['expires'], NOON_PLUS(180))
        self.assertEqual(record.expires, NOON_PLUS(180))
        self.assertEqual(record.name, 'WhisperNib – DESKTOP-01')
        self.assertEqual(record.role, 'user')
        self.assertIsNone(record.allowed_models)

    def test_there_are_no_cors_headers_whatever_the_origin(self):
        code = self.get_code()
        response = self.app_client.post(
            '/app/token', headers={'Origin': 'https://evil.example.test'},
            data={'grant_type': 'authorization_code', 'code': code, 'code_verifier': VERIFIER,
                  'redirect_uri': REDIRECT})
        self.assertEqual(response.status_code, 200)
        preflight = self.app_client.options(
            '/app/token', headers={'Origin': 'https://evil.example.test',
                                   'Access-Control-Request-Method': 'POST'})
        for answer in (response, preflight, self.app_client.get('/app/token')):
            self.assertEqual([h for h in answer.headers if h.lower().startswith('access-control-')],
                             [])
        self.assertEqual(preflight.status_code, 405)

    def test_the_key_name_is_the_device_cut_to_the_limit(self):
        key = self.key_of(self.token(self.get_code(device_name='d' * 100)))
        name = self.store.lookup(key).name
        self.assertEqual(len(name), accounts_app.MAX_NAME)
        self.assertTrue(name.startswith('WhisperNib – d'))
        key = self.key_of(self.token(self.get_code(device_name='  Renamed  ', sub='bob')))
        self.assertEqual(self.store.lookup(key).name, 'WhisperNib – Renamed')

    def test_the_lifetime_is_app_key_days_or_a_smaller_explicit_cap(self):
        for settings, days in (({}, 180), ({'app_key_days': 7}, 7), ({'max_key_days': 30}, 30),
                               ({'max_key_days': 0}, 180), ({'max_key_days': 400}, 180)):
            with self.subTest(settings=settings):
                browser = self.browser(**settings)
                code = self.get_code(browser, sub='u%d' % days)
                key = self.key_of(self.token(code, client=self.browser(**settings)))
                self.assertEqual(self.store.lookup(key).expires, NOON_PLUS(days))

    def test_the_audit_row_names_the_key_and_says_it_came_through_the_app(self):
        body = self.token(self.get_code()).json()
        rows = self.audit('key_issued')
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].actor, rows[0].target), ('entra:alice', 'key:%d' % body['key_id']))
        self.assertEqual(rows[0].detail, {'name': 'WhisperNib – DESKTOP-01',
                                          'prefix': body['prefix'], 'expires': NOON_PLUS(180),
                                          'via': 'app'})
        self.assertNotIn(body['key'], repr(self.accounting.audit_rows()))

    def test_an_administrator_gets_an_ordinary_key(self):
        base.admins_mod.Admins(self.db).grant('entra', 'alice')
        key = self.key_of(self.token(self.get_code()))
        self.assertEqual(self.store.lookup(key).role, 'user')

    def test_the_program_ends_before_the_code_knows_its_key(self):
        # #370: such a key counted against the owner's limit, and nobody had ever seen it
        class Ended(Exception):
            """Nothing cleans up after it, as after a process that has gone."""
        code = self.get_code()
        with mock.patch.object(app_codes.AppCodes, 'attach_key', side_effect=Ended), \
                self.assertRaises(Ended):
            self.token(code)
        self.assertEqual(self.store.list(), [])


class TokenRefusalTest(TokenCase):
    def assertInvalid(self, response, what=''):
        self.assertEqual(response.status_code, 400, what)
        self.assertEqual(response.json(), INVALID, what)
        self.assertIn('no-store', response.headers['cache-control'])

    def test_every_refusal_has_the_same_status_and_body(self):
        refusals = {}
        code = self.get_code()
        refusals['pkce'] = self.token(code, verifier='w' * 64)
        refusals['reused'] = self.token(code)                     # burnt by the wrong verifier
        refusals['redirect'] = self.token(self.get_code(sub='b'), redirect_uri=REDIRECT + '?x=1')
        refusals['grant_type'] = self.token(self.get_code(sub='c'), grant_type='password')
        refusals['unknown'] = self.token('not-a-code-' + 'x' * 40)
        refusals['empty'] = self.app_client.post('/app/token', data={})
        refusals['json'] = self.app_client.post('/app/token', json={'code': 'x'})
        expired = self.get_code(sub='d')
        self.clock.now += 61
        refusals['expired'] = self.token(expired)
        for what, response in refusals.items():
            self.assertInvalid(response, what)
        self.assertEqual(len({r.text for r in refusals.values()}), 1)     # byte for byte
        self.assertEqual(self.store.list(), [])                  # and nothing was issued

    def test_a_refusal_with_the_wrong_grant_type_leaves_the_code_for_the_right_one(self):
        code = self.get_code()
        self.assertInvalid(self.token(code, grant_type='password'))
        self.assertEqual(self.token(code).status_code, 200)

    def test_a_reused_code_revokes_the_key_the_first_use_got(self):
        code = self.get_code()
        first = self.token(code).json()
        again = self.token(code)
        self.assertInvalid(again)
        self.assertNotIn('key', again.text)
        self.assertIsNotNone(self.store.get(first['key_id']).revoked)
        self.assertIsNone(self.store.lookup(first['key']))        # not usable any more
        rows = self.audit('app_code_reused')
        self.assertEqual([(r.actor, r.target, r.detail) for r in rows],
                         [('entra:alice', 'key:%d' % first['key_id'],
                           {'key_id': first['key_id']})])
        revoked = self.audit('key_revoked')
        self.assertEqual([(r.target, r.detail.get('via')) for r in revoked],
                         [('key:%d' % first['key_id'], 'app')])

    def test_a_reuse_while_the_first_use_makes_its_key_leaves_no_key(self):
        # #355: the second redemption runs at the point where the first has claimed the code
        # and has no key to name yet
        code = self.get_code()
        second_client, second = self.browser(), []
        store_class = accounts_app.keys_mod.KeyStore
        real = store_class.issue

        def presented_again_first(store, *args, **kwargs):
            second.append(self.token(code, client=second_client))
            return real(store, *args, **kwargs)
        with mock.patch.object(store_class, 'issue', presented_again_first):
            first = self.token(code)
        self.assertEqual(len(second), 1)
        self.assertInvalid(second[0])
        self.assertInvalid(first)
        self.assertEqual(self.store.list(), [])

    def test_a_reuse_right_after_the_key_is_made_leaves_no_working_key(self):
        code = self.get_code()
        second_client, second = self.browser(), []
        store_class = accounts_app.keys_mod.KeyStore
        real = store_class.issue

        def presented_again_after(store, *args, **kwargs):
            key = real(store, *args, **kwargs)
            second.append(self.token(code, client=second_client))
            return key
        with mock.patch.object(store_class, 'issue', presented_again_after):
            first = self.token(code)
        self.assertInvalid(second[0])
        self.assertInvalid(first)
        self.assertEqual([k.status(self.clock()) for k in self.store.list()], ['revoked'])

    def test_a_third_use_does_not_audit_the_revocation_again(self):
        code = self.get_code()
        self.token(code)
        self.token(code)
        self.token(code)
        self.assertEqual(len(self.audit('key_revoked')), 1)

    def test_the_cap_on_active_keys_is_checked_when_the_code_is_redeemed(self):
        browser = self.browser(max_keys_per_user=1)
        client = self.browser(max_keys_per_user=1)
        self.assertEqual(self.token(self.get_code(browser), client=client).status_code, 200)
        second = self.get_code(browser)
        self.assertInvalid(self.token(second, client=client))
        self.assertEqual(len(self.store.list()), 1)
        self.assertInvalid(self.token(second, client=client))     # the code is spent, too

    def test_the_cap_counts_keys_made_after_the_code_was_issued(self):
        browser = self.browser(max_keys_per_user=1)
        client = self.browser(max_keys_per_user=1)
        code = self.get_code(browser)
        self.issue(browser, 'made meanwhile')                     # takes the only place
        self.assertInvalid(self.token(code, client=client))
        self.assertEqual([k.name for k in self.store.list()], ['made meanwhile'])

    def test_a_code_cannot_be_redeemed_by_whoever_lacks_the_verifier(self):
        code = self.get_code()
        self.assertInvalid(self.token(code, verifier='x' * 43))
        self.assertInvalid(self.token(code))                      # burnt, even for the real app


class RevokeTest(TokenCase):
    def make_key(self, sub='alice'):
        return self.token(self.get_code(sub=sub)).json()

    def revoke(self, key, **headers):
        if key is not None:
            headers.setdefault('Authorization', 'Bearer ' + key)
        return self.app_client.post('/app/revoke', headers=headers)

    def test_it_revokes_exactly_the_key_that_is_presented(self):
        mine, other, theirs = self.make_key(), self.make_key(), self.make_key('bob')
        response = self.revoke(mine['key'])
        self.assertEqual((response.status_code, response.content), (204, b''))
        self.assertIsNotNone(self.store.get(mine['key_id']).revoked)
        self.assertIsNone(self.store.get(other['key_id']).revoked)
        self.assertIsNone(self.store.get(theirs['key_id']).revoked)
        self.assertIsNone(self.store.lookup(mine['key']))
        self.assertIsNotNone(self.store.lookup(other['key']))

    def test_the_audit_row_says_it_was_the_app(self):
        key = self.make_key()
        self.revoke(key['key'])
        rows = self.audit('key_revoked')
        self.assertEqual([(r.actor, r.target, r.detail) for r in rows],
                         [('entra:alice', 'key:%d' % key['key_id'],
                           {'prefix': key['prefix'], 'via': 'app'})])

    def test_a_missing_unknown_or_malformed_key_is_401(self):
        key = self.make_key()
        for headers in ({}, {'Authorization': 'Bearer'}, {'Authorization': 'Bearer '},
                        {'Authorization': 'Bearer wn_' + 'A' * 43},
                        {'Authorization': 'Basic ' + key['key']},
                        {'Authorization': key['key']}, {'Authorization': 'Bearer nope'},
                        {'Authorization': 'Bearer ' + key['key'] + ' extra'}):
            with self.subTest(headers=headers):
                response = self.app_client.post('/app/revoke', headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers['www-authenticate'], 'Bearer')
        self.assertIsNone(self.store.get(key['key_id']).revoked)

    def test_a_key_that_is_already_revoked_or_expired_is_401(self):
        key = self.make_key()
        self.assertEqual(self.revoke(key['key']).status_code, 204)
        self.assertEqual(self.revoke(key['key']).status_code, 401)
        self.assertEqual(len(self.audit('key_revoked')), 1)
        later = self.make_key('bob')
        self.clock.now = later['expires'] + 1
        self.assertEqual(self.revoke(later['key']).status_code, 401)

    def test_the_key_goes_in_the_header_not_the_url_or_the_form(self):
        key = self.make_key()
        self.assertEqual(self.app_client.post('/app/revoke', data={'key': key['key']}).status_code,
                         401)
        self.assertEqual(self.app_client.post('/app/revoke?key=' + key['key']).status_code, 401)
        self.assertIsNone(self.store.get(key['key_id']).revoked)

    def test_there_are_no_cors_headers(self):
        key = self.make_key()
        response = self.revoke(key['key'], Origin='https://evil.example.test')
        self.assertEqual([h for h in response.headers if h.lower().startswith('access-control-')],
                         [])


class RateLimitTest(TokenCase):
    def test_the_11th_token_request_in_a_minute_is_429(self):
        for n in range(10):
            self.assertEqual(self.token('nope').status_code, 400, n)
        response = self.token('nope')
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json(), {'error': 'rate_limited'})
        self.assertEqual(response.headers['retry-after'], '60')
        self.assertNotIn('access-control-allow-origin', response.headers)
        self.clock.now += 61                                # the window is over
        self.assertEqual(self.token('nope').status_code, 400)

    def test_a_refused_request_is_not_processed_at_all(self):
        # a window shorter than the code's 60 s, so the code is still good when it ends
        with mock.patch.object(accounts_app, 'RATE_WINDOW_S', 20):
            code = self.get_code()
            for _ in range(10):
                self.token('nope')
            self.assertEqual(self.token(code).status_code, 429)    # a good one, but too many
            self.clock.now += 21
            self.assertEqual(self.token(code).status_code, 200)    # and the code was not burnt

    def test_the_31st_authorize_request_in_a_minute_is_429(self):
        for n in range(30):
            self.assertEqual(self.authorize().status_code, 200, n)
        response = self.authorize()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers['retry-after'], '60')
        self.assertNotIn('location', response.headers)
        self.clock.now += 61
        self.assertEqual(self.authorize().status_code, 200)

    def test_the_two_endpoints_count_separately(self):
        for _ in range(30):
            self.authorize()
        self.assertEqual(self.token('nope').status_code, 400)

    def from_address(self, app, ip):
        client = base.TestClient(app, base_url=base.PUBLIC, client=(ip, 50000),
                                 follow_redirects=False)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def test_each_address_has_its_own_count(self):
        app = self.make_app()
        first, second = self.from_address(app, '192.0.2.1'), self.from_address(app, '192.0.2.2')
        for _ in range(10):
            first.post('/app/token', data={})
        self.assertEqual(first.post('/app/token', data={}).status_code, 429)
        self.assertEqual(second.post('/app/token', data={}).status_code, 400)

    # ---- who may say which address a request came from (behind Traefik) ----------------------

    PEER = '192.0.2.1'                  # documentation addresses (RFC 5737)
    REAL = '203.0.113.7'

    def proxied_app(self, resolver=None, **settings):
        return accounts_app.create_app(
            self.settings(**settings), http_client=base.fake.http_client(*self.idps.values()),
            clock=self.clock, resolver=resolver)

    def counted_as(self, app, peer, forwarded=None):
        """The address the service counted one /app/token request under, when it came from
        `peer` carrying `forwarded` as X-Forwarded-For."""
        client = self.from_address(app, peer)
        headers = {} if forwarded is None else {'X-Forwarded-For': forwarded}
        self.assertEqual(client.post('/app/token', data={}, headers=headers).status_code, 400)
        (kind, address), = app.state.rate_table
        self.assertEqual(kind, 'token')
        return address

    def test_behind_a_trusted_proxy_the_limit_counts_the_real_client(self):
        app = self.proxied_app(trusted_proxies=self.PEER)
        self.assertEqual(self.counted_as(app, self.PEER, self.REAL), self.REAL)

    def test_a_client_that_is_not_a_trusted_proxy_cannot_choose_its_address(self):
        app = self.proxied_app(trusted_proxies=self.PEER)
        self.assertEqual(self.counted_as(app, '198.51.100.9', self.REAL), '198.51.100.9')

    def test_by_default_no_one_is_trusted(self):
        app = self.proxied_app()
        self.assertEqual(self.counted_as(app, self.PEER, self.REAL), self.PEER)

    def test_the_rightmost_address_that_is_not_a_proxy_is_the_client(self):
        # Traefik appends the address it saw; whatever the client sent comes before it
        app = self.proxied_app(trusted_proxies=self.PEER)
        for header, expected in ((self.REAL, self.REAL),
                                 ('198.51.100.66, ' + self.REAL, self.REAL),
                                 (self.REAL + ', ' + self.PEER, self.REAL),
                                 ('2001:db8::5', '2001:db8::5'),
                                 ('garbage', self.PEER), ('', self.PEER),
                                 (self.REAL + ', not-an-address', self.PEER),
                                 (self.PEER, self.PEER)):
            with self.subTest(header=header):
                app.state.rate_table.clear()
                self.assertEqual(self.counted_as(app, self.PEER, header), expected)

    def test_a_trusted_proxy_that_sends_no_header_is_counted_as_itself(self):
        app = self.proxied_app(trusted_proxies=self.PEER)
        self.assertEqual(self.counted_as(app, self.PEER), self.PEER)

    def test_a_proxy_named_by_host_is_looked_up_again_so_a_new_container_address_works(self):
        answers = {'traefik': {'192.0.2.10'}}
        asked = []

        def resolver(name):
            asked.append(name)
            return answers[name]
        app = self.proxied_app(resolver=resolver, trusted_proxies='traefik')
        self.assertEqual(self.counted_as(app, '192.0.2.10', self.REAL), self.REAL)
        app.state.rate_table.clear()
        answers['traefik'] = {'192.0.2.20'}                  # the proxy was recreated
        self.assertEqual(self.counted_as(app, '192.0.2.20', self.REAL), '192.0.2.20')   # not yet
        app.state.rate_table.clear()
        self.clock.now += accounts_app.PROXY_RESOLVE_TTL_S + 1
        self.assertEqual(self.counted_as(app, '192.0.2.20', self.REAL), self.REAL)
        app.state.rate_table.clear()
        self.assertEqual(self.counted_as(app, '192.0.2.10', self.REAL), '192.0.2.10')   # not any more
        self.assertEqual(set(asked), {'traefik'})

    def test_a_failed_lookup_keeps_the_last_good_answer_and_never_trusts_everyone(self):
        calls = []

        def resolver(name):
            calls.append(name)
            if len(calls) > 1:
                raise OSError('no such host')
            return {'192.0.2.10'}
        app = self.proxied_app(resolver=resolver, trusted_proxies='traefik')
        self.assertEqual(self.counted_as(app, '192.0.2.10', self.REAL), self.REAL)
        self.clock.now += accounts_app.PROXY_RESOLVE_TTL_S + 1
        app.state.rate_table.clear()
        self.assertEqual(self.counted_as(app, '192.0.2.10', self.REAL), self.REAL)      # kept
        app.state.rate_table.clear()
        self.assertEqual(self.counted_as(app, '198.51.100.9', self.REAL), '198.51.100.9')

    def test_a_host_that_does_not_resolve_trusts_nobody(self):
        def resolver(name):
            raise OSError('no such host')
        app = self.proxied_app(resolver=resolver, trusted_proxies='traefik')
        self.assertEqual(self.counted_as(app, self.PEER, self.REAL), self.PEER)

    def test_a_wildcard_or_a_malformed_entry_is_refused_at_start(self):
        for bad in ('*', '192.0.2.1, *', '0.0.0.0/0', 'host with space', 'a' * 300, 'http://x'):
            with self.subTest(trusted_proxies=bad), self.assertRaises(accounts_app.KeyConfigError):
                self.proxied_app(trusted_proxies=bad)

    def test_uvicorn_does_not_rewrite_the_address_on_its_own(self):
        # one place decides who is trusted: the service, from its own setting
        config = accounts_app.uvicorn_config(self.settings(), self.make_app())
        self.assertFalse(config.proxy_headers)
    def test_the_table_stays_bounded_under_a_flood_from_many_addresses(self):
        with mock.patch.object(accounts_app, 'RATE_TABLE_MAX', 4):
            app = self.make_app()
            for n in range(20):
                self.from_address(app, '192.0.2.%d' % (n + 1)).post('/app/token', data={})
            self.assertLessEqual(len(app.state.rate_table), 4)
            # the newest address is still counted, so a flood does not switch the limit off
            newest = self.from_address(app, '192.0.2.99')
            for _ in range(10):
                newest.post('/app/token', data={})
            self.assertEqual(newest.post('/app/token', data={}).status_code, 429)


class PrivacyTest(TokenCase):
    def test_no_secret_of_the_flow_reaches_a_log_an_audit_row_or_a_stray_response(self):
        handed = []

        def sentinel(nbytes=32):
            value = ('SENTINEL%03d' % len(handed)).ljust(43, 'X')[:43]
            handed.append(value)
            return value

        seen = []
        # the test's own HTTP clients (the browser, the app) log each request line at INFO,
        # query string included; that is the simulated client, not the service under test
        httpx_log = logging.getLogger('httpx')
        self.addCleanup(httpx_log.setLevel, httpx_log.level)
        httpx_log.setLevel(logging.WARNING)

        def record(response):
            response.read()
            seen.append((str(response.request.url), response.headers.get('location', ''),
                         response.text))

        with mock.patch.object(secrets, 'token_urlsafe', side_effect=sentinel), \
                base.captured_logs() as log_stream:
            browser = self.browser()
            browser.event_hooks['response'].append(record)
            app = self.browser()
            app.event_hooks['response'].append(record)
            code = self.get_code(browser)
            body = self.token(code, client=app).json()
            self.assertEqual(self.token(code, client=app).status_code, 400)     # a replay too
            self.assertEqual(app.post('/app/revoke', headers={
                'Authorization': 'Bearer ' + body['key']}).status_code, 401)    # (revoked by it)
        key = body['key'] if body['key'].startswith('wn_') else None
        self.assertTrue(handed and len(set(handed)) == len(handed))
        # the key is a "wn_" + sentinel: its secret part
        secret_key = body['key'][3:]
        self.assertIn(secret_key, handed)
        self.assertEqual(key, 'wn_' + secret_key)
        logged = log_stream.getvalue()
        audit_text = repr(self.accounting.audit_rows())
        for value in handed:
            self.assertNotIn(value, logged, 'a log line carries a secret')
            self.assertNotIn(value, audit_text, 'an audit row carries a secret')
        self.assertIn('SENTINEL', repr(handed))                  # the control: sentinels existed
        # responses: the key appears in exactly one body; the code only in the one redirect
        key_hits = [url for url, _, text in seen if secret_key in text]
        self.assertEqual(key_hits, ['https://accounts.example.test/app/token'])
        self.assertEqual(sum(secret_key in location for _, location, _ in seen), 0)
        code_hits = [(url, kind) for url, location, text in seen
                     for kind, field in (('location', location), ('body', text)) if code in field]
        self.assertEqual(code_hits, [('https://accounts.example.test/app/authorize/confirm',
                                      'location')])


def NOON_PLUS(days):
    return base.NOON + days * 86400


if __name__ == '__main__':
    unittest.main()
