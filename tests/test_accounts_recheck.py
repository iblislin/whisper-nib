# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The re-check of the sign-in gate with a refresh token (server/accounts/recheck.py, tokenbox.py;
#29, docs/research/accounts-refresh-recheck.md): who leaves the gate group loses keys and session
within the stated bound, and nobody else does.

The identity provider is the in-process fake (tests/accounts_fake_idp.py), the clock is the test's,
and the worker's rounds are called by the test (`tick()`), except in WorkerThreadTest. "The
gateway" here is what the gateway uses to answer "whose key is this?": an Authenticator over a
KeyStore of its own, with its own 30 s cache. A crash is a BaseException raised at the chosen
step, followed by a new app on the same database.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_accounts_recheck -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import base64
import contextlib
import io
import re
import sqlite3
import types
import unittest
import urllib.parse
from contextlib import closing
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests import test_accounts as base  # noqa: E402  (skips itself when the dependencies are missing)
from tests import wait_support  # noqa: E402

MISSING = base.MISSING
if not MISSING:
    from accounts import app as accounts_app
    from accounts import app_codes, config, oidc, recheck, tokenbox
    from gateway import app as gateway_app
    from gateway import backends, keyctl, keys
    from gateway import config as gateway_config
    from tests import accounts_fake_idp as fake

MINUTE, HOUR, DAY = 60, 3600, 86400
INTERVAL = 60 * MINUTE          # the defaults of accounts/config.py
GRACE = 72 * HOUR
FIRST = 14 * DAY
KEY_A = base64.b64encode(b'A' * 32).decode()
KEY_B = base64.b64encode(b'B' * 32).decode()
ALICE, BOB = ('corp', 'alice'), ('corp', 'bob')


class Crash(BaseException):
    """The process dies here: no `except Exception` of the program sees it."""


@unittest.skipIf(MISSING, MISSING)
class RecheckCase(base.AccountsCase):
    """`corp` (gates: tenant and group) is re-checked; `entra` and `gitlab` are not."""
    rechecked = ('corp',)

    def setUp(self):
        self.key_lines = [KEY_A]
        super().setUp()
        self.corp = self.idps['corp']
        self.corp.scopes_supported = ['openid', 'profile', 'offline_access']
        self.gateway = keys.Authenticator(
            keys.KeyStore(self.db, clock=self.clock, create=False))

    def write_providers(self, mutate=None):
        def switch_on(entries):
            for entry in entries:
                if entry['id'] in self.rechecked:
                    entry['recheck'] = True
            if mutate:
                mutate(entries)
        super().write_providers(switch_on)

    def settings(self, **over):
        path = os.path.join(self.tmp, 'token-keys')
        with open(path, 'w', encoding='ascii') as f:
            f.write('# newest first\n' + '\n'.join(self.key_lines) + '\n')
        return super().settings(**{'token_key_file': path, **over})

    def make_app(self, **settings):
        self.app = accounts_app.create_app(
            self.settings(**settings), http_client=fake.http_client(*self.idps.values()),
            clock=self.clock, background=False)
        self.rechecks = self.app.state.rechecks
        return self.app

    # ---- moves -----------------------------------------------------------------------------

    def later(self, seconds):
        self.clock.now += seconds

    def tick_after(self, seconds):
        self.later(seconds)
        self.rechecks.tick()

    def restart(self, **settings):
        """The process is gone and a new one opens the same database."""
        self.client = self.browser(**settings)

    def new_key(self, client=None, name='laptop'):
        page = self.issue(client or self.client, name).text
        return base.KEY_RE.search(page).group(0)

    def works(self, key):
        """Does the gateway accept it (through the cache it really has)?"""
        return self.gateway.authenticate('Bearer ' + key) is not None

    def works_fresh(self, key):
        self.gateway.store.forget_cached()
        return self.works(key)

    def signed_in(self, client=None):
        return (client or self.client).get('/keys').status_code == 200

    def leave_group(self, sub='alice', groups=('some-other-group',)):
        self.corp.people[sub] = {'sub': sub, 'tid': base.TENANT, 'groups': list(groups)}

    def refused_sign_in(self):
        """What a sign-in of alice's that fails the gate tells the re-check."""
        self.rechecks.sign_in_refused(ALICE, {'sub': 'alice', 'tid': base.TENANT,
                                              'groups': ['other']})

    def keyctl(self, *args):
        """(exit status, what it printed) of a keyctl command, on the test's clock."""
        store, ledger = keys.KeyStore, keyctl.accounting.Accounting.from_settings
        with mock.patch.object(keyctl.time, 'time', self.clock), \
                mock.patch.object(keyctl.keys, 'KeyStore',
                                  lambda *a, **k: store(*a, clock=self.clock, **k)), \
                mock.patch.object(keyctl.accounting.Accounting, 'from_settings',
                                  lambda s: ledger(s, clock=self.clock)), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(out):
            return keyctl.main(['--db', self.db, *args]), out.getvalue()

    def status(self, index=0):
        return self.store.list()[index].status(self.clock())

    def assertSuspended(self, key, *reasons):
        """Refused by the gateway, nothing revoked, and the reasons are in the audit log."""
        self.assertFalse(self.works_fresh(key))
        self.assertEqual({r.status(self.clock()) for r in self.store.list()}, {'suspended'})
        self.assertEqual(self.trail('key_revoked', 'access_ended'), [])
        self.assertEqual([d['reason'] for *_, d in self.trail('access_suspended')], list(reasons))

    def row(self, owner=ALICE):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            found = db.execute('SELECT * FROM owner_rechecks WHERE provider = ? AND subject = ?',
                               owner).fetchone()
            return None if found is None else dict(found)

    def trail(self, *actions):
        return [(r.actor, r.action, r.target, r.detail) for r in self.accounting.audit_rows()
                if r.action in actions]

    def revoked(self):
        return [(target, detail['reason']) for _, _, target, detail in self.trail('key_revoked')]


# ---- access that ends while a request runs (#355) ---------------------------------------------

class EndedMeanwhileTest(RecheckCase):
    """The ending is run at the exact point inside the request: no timing, no luck."""

    def end_before(self, target, name, owner):
        """Patch `target.name` so that the owner's access ends just before it runs."""
        real = getattr(target, name)

        def ended_first(*args, **kwargs):
            self.rechecks._end(owner, 'gate_lost')
            return real(*args, **kwargs)
        return mock.patch.object(target, name, ended_first)

    def assertNotSignedIn(self, response):
        self.assertEqual((response.status_code, response.headers['location']), (303, '/'))
        self.assertFalse(self.signed_in())

    def test_a_sign_in_that_finishes_after_the_end_gives_no_session(self):
        for provider in ('corp', 'entra'):          # re-checked, and not
            with self.subTest(provider=provider):
                self.client.cookies.clear()
                with self.end_before(oidc.OidcClient, 'exchange', (provider, 'alice')):
                    self.assertNotSignedIn(self.callback(provider, 'alice'))

    def test_the_next_sign_in_is_judged_on_its_own(self):
        with self.end_before(oidc.OidcClient, 'exchange', ALICE):
            self.callback('corp', 'alice')
        self.sign_in('corp', 'alice')

    def test_a_consent_that_finishes_after_the_end_gives_no_code(self):
        self.sign_in('corp', 'alice')
        verifier = 'v' * 64
        self.client.get('/app/authorize', params={
            'redirect_uri': 'http://127.0.0.1:49152/callback', 'state': 'S' * 32,
            'code_challenge': oidc.pkce_challenge(verifier), 'code_challenge_method': 'S256'})
        page = self.client.get('/app/consent').text
        form = {'csrf': base.csrf_of(page), 'decision': 'allow',
                'txn': re.search(r'name="txn" value="([^"]+)"', page).group(1)}
        with self.end_before(app_codes.AppCodes, 'issue', ALICE):
            response = self.client.post('/app/authorize/confirm', data=form)
        self.assertEqual((response.status_code, response.headers['location']), (303, '/'))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM app_codes').fetchone()[0], 0)

    def test_keyctl_revoke_owner_stops_a_web_key_that_is_being_made(self):
        self.sign_in('corp', 'alice')
        form = {'csrf': self.csrf(self.client), 'name': 'laptop', 'end': '30', 'zone': 'UTC'}
        real, ran = keys.KeyStore.issue, []

        def revoked_first(store, *args, **kwargs):
            ran.append(self.keyctl('revoke', '--owner', 'corp:alice'))
            return real(store, *args, **kwargs)
        with mock.patch.object(keys.KeyStore, 'issue', revoked_first):
            response = self.client.post('/keys', data=form)
        self.assertEqual(len(ran), 1)
        self.assertEqual((response.status_code, response.headers['location']), (303, '/'))
        self.assertEqual(self.store.list(), [])
        self.assertFalse(self.signed_in())

    def test_keyctl_revoke_owner_voids_a_code_that_has_no_key_yet(self):
        self.sign_in('corp', 'alice')
        codes = app_codes.AppCodes(self.db, clock=self.clock)
        verifier, uri = 'v' * 64, 'http://127.0.0.1:49152/callback'
        code = codes.issue(ALICE, oidc.pkce_challenge(verifier), uri, 'DESKTOP-01')
        other = codes.issue(BOB, oidc.pkce_challenge(verifier), uri, 'DESKTOP-02')
        self.keyctl('revoke', '--owner', 'corp:alice')
        self.assertIsInstance(codes.redeem(code, verifier, uri), app_codes.Refusal)
        self.assertIsInstance(codes.redeem(other, verifier, uri), app_codes.Grant)


# ---- the ways access ends ---------------------------------------------------------------------

class AccessEndsTest(RecheckCase):
    def test_a_member_keeps_access_and_is_asked_once_per_interval(self):
        self.sign_in('corp')
        key = self.new_key()
        for hour in range(1, 6):
            self.tick_after(INTERVAL)
            self.assertEqual(len(self.corp.refreshes), hour)
            self.rechecks.tick()                              # nothing is due: nobody is asked
            self.assertEqual(len(self.corp.refreshes), hour)
        self.assertTrue(self.works(key))
        self.assertTrue(self.signed_in())
        self.assertEqual(self.trail('access_ended', 'access_suspended', 'key_revoked'), [])

    def test_leaving_the_group_ends_keys_and_session_within_the_bound(self):
        self.sign_in('corp')
        first, second = self.new_key(name='one'), self.new_key(name='two')
        self.tick_after(INTERVAL)
        self.assertTrue(self.works(first) and self.works(second))
        self.leave_group()                                    # the moment of removal
        bound = INTERVAL + recheck.TICK_S + keys.CACHE_TTL_S
        waited = 0
        while waited < bound - keys.CACHE_TTL_S:
            self.tick_after(recheck.TICK_S)
            waited += recheck.TICK_S
            self.works(first), self.works(second)             # keeps the gateway's cache warm
        self.later(keys.CACHE_TTL_S)
        self.assertFalse(self.works(first))
        self.assertFalse(self.works(second))
        self.assertFalse(self.signed_in())
        self.assertEqual({r.status(self.clock()) for r in self.store.list()}, {'revoked'})
        ids = [r.id for r in self.store.list()]
        prefixes = [r.display_prefix for r in self.store.list()]
        self.assertEqual(self.trail('key_revoked', 'access_ended'), [
            ('recheck', 'key_revoked', 'key:%d' % ids[0],
             {'prefix': prefixes[0], 'reason': 'gate_lost'}),
            ('recheck', 'key_revoked', 'key:%d' % ids[1],
             {'prefix': prefixes[1], 'reason': 'gate_lost'}),
            ('recheck', 'access_ended', 'corp:alice', {'reason': 'gate_lost'})])
        self.assertIsNone(self.row())                         # the refresh token went too

    def test_a_key_without_an_end_is_suspended_and_revoked_like_any_other(self):
        self.restart(max_key_days=0)                    # keys that never expire are allowed (#342)
        self.sign_in('corp')
        key = base.KEY_RE.search(self.issue(self.client, 'endless', end='never').text).group(0)
        self.assertIsNone(self.store.lookup(key).expires)
        self.tick_after(INTERVAL)
        self.assertTrue(self.works_fresh(key))
        self.rechecks.sign_in_refused(ALICE, {'sub': 'alice', 'tid': base.TENANT})   # no proof
        self.assertEqual(self.status(), 'suspended')
        self.assertFalse(self.works_fresh(key))
        self.sign_in('corp', client=self.browser(max_key_days=0))
        self.assertTrue(self.works_fresh(key))
        self.leave_group()
        self.tick_after(INTERVAL)
        self.assertFalse(self.works_fresh(key))
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_an_empty_group_list_is_proof(self):
        # GitLab sends `groups_direct: []` for somebody who is in no group: the claim is there
        self.sign_in('corp')
        key = self.new_key()
        self.leave_group(groups=())
        self.tick_after(INTERVAL)
        self.assertFalse(self.works_fresh(key))
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_two_owners_are_independent(self):
        alice, bob = self.sign_in('corp'), self.other_browser('corp', 'bob')
        hers, his = self.new_key(alice), self.new_key(bob)
        self.leave_group('alice')
        self.tick_after(INTERVAL)
        self.assertFalse(self.works_fresh(hers))
        self.assertTrue(self.works_fresh(his))
        self.assertFalse(self.signed_in(alice))
        self.assertTrue(self.signed_in(bob))
        self.assertEqual(len(self.trail('key_revoked')), 1)

    def test_an_owner_whose_check_blows_up_does_not_stop_the_others(self):
        alice, bob = self.sign_in('corp'), self.other_browser('corp', 'bob')
        self.new_key(alice)
        his = self.new_key(bob)
        self.leave_group('bob')
        real = self.rechecks._box.open

        def explode(owner, sealed):
            if owner == ALICE:
                raise RuntimeError('unexpected')
            return real(owner, sealed)
        with mock.patch.object(self.rechecks._box, 'open', side_effect=explode):
            self.tick_after(INTERVAL)
        self.assertFalse(self.works_fresh(his))

    def test_every_session_ends_and_signing_in_again_does_not_bring_the_keys_back(self):
        laptop, phone = self.sign_in('corp'), self.sign_in('corp', client=self.browser())
        copied = laptop.cookies.get(base.COOKIE)
        key = self.new_key(laptop)
        self.leave_group()
        self.tick_after(INTERVAL)
        self.assertFalse(self.signed_in(laptop) or self.signed_in(phone))
        denied = self.callback('corp', client=self.browser(), claims=self.corp.people['alice'])
        self.assertEqual(denied.status_code, 403)
        # back in the group: a new session works, the old key and the old cookie do not
        again = self.sign_in('corp', client=self.browser())
        self.assertTrue(self.signed_in(again))
        self.assertFalse(self.works_fresh(key))
        thief = self.browser()
        thief.cookies.set(base.COOKIE, copied, domain='accounts.example.test', path='/')
        self.assertFalse(self.signed_in(thief))

    def test_a_denied_sign_in_ends_access_at_once(self):
        self.sign_in('corp')
        key = self.new_key()
        denied = self.callback('corp', client=self.browser(), claims={
            'sub': 'alice', 'tid': base.TENANT, 'groups': ['other']})
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(self.works_fresh(key))
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_a_stranger_who_is_denied_leaves_no_trace_beyond_the_denied_sign_in(self):
        self.callback('corp', claims={'sub': 'eve', 'tid': base.TENANT, 'groups': ['other']})
        self.assertEqual(self.trail('access_ended', 'key_revoked'), [])

    def test_a_key_request_that_was_let_in_just_before_leaves_no_key(self):
        self.sign_in('corp')
        self.leave_group()
        real = keys.KeyStore.issue

        def cut_first(store, *args, **kwargs):
            self.tick_after(INTERVAL)                 # the access ends between check and insert
            return real(store, *args, **kwargs)
        form = {'csrf': self.csrf(self.client), 'name': 'late', 'end': '30', 'zone': 'UTC'}
        with mock.patch.object(keys.KeyStore, 'issue', cut_first):
            answer = self.client.post('/keys', data=form)
        self.assertEqual((answer.status_code, answer.headers['location']), (303, '/'))
        self.assertEqual(self.store.list(), [])

    def test_access_that_ends_right_after_the_key_is_made(self):
        real = keys.KeyStore.issue

        def cut_after(store, *args, **kwargs):
            key = real(store, *args, **kwargs)
            self.refused_sign_in()
            return key
        self.sign_in('corp')
        form = {'csrf': self.csrf(self.client), 'name': 'late', 'end': '30', 'zone': 'UTC'}
        with mock.patch.object(keys.KeyStore, 'issue', cut_after):
            answer = self.client.post('/keys', data=form)
        self.assertEqual((answer.status_code, answer.headers['location']), (303, '/'))
        self.assertIsNone(base.KEY_RE.search(answer.text))
        verifier, uri = 'v' * 64, 'http://127.0.0.1:49152/callback'
        code = app_codes.AppCodes(self.db, clock=self.clock).issue(
            ALICE, oidc.pkce_challenge(verifier), uri, 'laptop')
        with mock.patch.object(keys.KeyStore, 'issue', cut_after):
            answer = self.client.post('/app/token', data={
                'grant_type': 'authorization_code', 'code': code, 'code_verifier': verifier,
                'redirect_uri': uri})
        self.assertEqual((answer.status_code, answer.json()), (400, {'error': 'invalid_grant'}))
        self.assertEqual({r.status(self.clock()) for r in self.store.list()}, {'revoked'})

    def test_an_app_code_in_flight_leaves_no_working_key(self):
        verifier, uri = 'v' * 64, 'http://127.0.0.1:49152/callback'
        codes = app_codes.AppCodes(self.db, clock=self.clock)
        form = {'grant_type': 'authorization_code', 'code_verifier': verifier,
                'redirect_uri': uri}
        for moment in ('before the redemption', 'after it'):
            with self.subTest(moment):
                self.sign_in('corp', client=self.browser())
                form['code'] = codes.issue(ALICE, oidc.pkce_challenge(verifier), uri, 'laptop')
                real = keys.KeyStore.issue

                def cut_first(store, *args, **kwargs):
                    self.refused_sign_in()
                    return real(store, *args, **kwargs)
                if moment == 'after it':
                    with mock.patch.object(keys.KeyStore, 'issue', cut_first):
                        answer = self.client.post('/app/token', data=form)
                else:
                    self.refused_sign_in()
                    answer = self.client.post('/app/token', data=form)
                self.assertEqual((answer.status_code, answer.json()),
                                 (400, {'error': 'invalid_grant'}))
                self.assertFalse([r for r in self.store.list()
                                  if r.status(self.clock()) == 'active'])

    def test_a_provider_without_recheck_is_left_alone(self):
        self.idps['entra'].scopes_supported = ['openid', 'offline_access']
        self.sign_in('entra')
        key = self.new_key()
        start = self.browser().get('/login/entra').headers['location']
        self.assertNotIn('offline_access', start)
        self.tick_after(30 * DAY - 60)
        self.assertEqual(self.idps['entra'].refreshes, [])
        self.assertTrue(self.works_fresh(key))
        self.assertIsNone(self.row(('entra', 'alice')))


# ---- a sign of a loss that is no proof: access stops as fast, no key is destroyed ----------------

class SuspendedAtOnceTest(RecheckCase):
    def setUp(self):
        super().setUp()
        self.sign_in('corp')
        self.key = self.new_key()
        self.tick_after(INTERVAL)

    def test_a_refused_refresh_suspends_and_a_sign_in_brings_the_keys_back(self):
        for count, error in enumerate(('invalid_grant', 'consent_required'), 1):
            with self.subTest(error=error):
                self.corp.refuses['alice'] = error
                self.assertTrue(self.signed_in())
                self.tick_after(INTERVAL)
                self.assertSuspended(self.key, *['refused'] * count)
                self.assertFalse(self.signed_in())
                self.assertIsNone(self.row()['token'])          # dead: not kept
                self.sign_in('corp')
                self.assertTrue(self.works_fresh(self.key))
                del self.corp.refuses['alice']
                self.tick_after(INTERVAL)
                self.assertTrue(self.works_fresh(self.key))

    def test_a_provider_that_leaves_the_groups_out_of_refreshed_tokens(self):
        # what nobody knows about Entra: the whole company in the first round
        bob = self.other_browser('corp', 'bob')
        his = self.new_key(bob)
        for sub in ('alice', 'bob'):
            self.corp.people[sub] = {'sub': sub, 'tid': base.TENANT}
        self.tick_after(INTERVAL)
        self.assertSuspended(self.key, 'claim_missing', 'claim_missing')
        self.assertFalse(self.works_fresh(his))
        self.assertFalse(self.signed_in() or self.signed_in(bob))
        self.sign_in('corp')                            # the sign-in's token has the claim
        self.assertTrue(self.works_fresh(self.key))
        self.assertFalse(self.works_fresh(his))

    def test_the_checks_go_on_and_bring_everybody_back_when_the_claim_returns(self):
        self.corp.people['alice'] = {'sub': 'alice', 'tid': base.TENANT}
        for _ in range(3):
            self.tick_after(INTERVAL)
            self.assertSuspended(self.key, 'claim_missing')     # one record, not one an hour
        self.corp.people['alice']['groups'] = [base.GROUP_OK]
        self.tick_after(INTERVAL)
        self.assertTrue(self.works_fresh(self.key))
        self.assertEqual(len(self.trail('access_resumed')), 1)

    def test_a_missing_claim_at_sign_in_is_refused_and_suspends(self):
        denied = self.callback('corp', client=self.browser(),
                               claims={'sub': 'alice', 'tid': base.TENANT})
        self.assertEqual(denied.status_code, 403)
        self.assertSuspended(self.key, 'claim_missing')
        self.assertFalse(self.signed_in())
        self.sign_in('corp')
        self.assertTrue(self.works_fresh(self.key))

    def test_a_stranger_without_the_claim_leaves_nothing_behind(self):
        self.callback('corp', client=self.browser(), claims={'sub': 'eve', 'tid': base.TENANT})
        self.assertIsNone(self.row(('corp', 'eve')))
        self.assertEqual(self.trail('access_suspended'), [])

    def test_a_missing_claim_does_not_excuse_a_claim_that_does_not_fit(self):
        self.corp.people['alice'] = {'sub': 'alice', 'tid': base.OTHER_TENANT}
        self.tick_after(INTERVAL)
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def change_gate(self, group):
        self.write_providers(lambda entries: entries[1]['gate'][1].update(contains_any=[group]))
        self.restart()

    def test_a_mistyped_group_id_destroys_nothing_and_its_correction_brings_all_back(self):
        self.change_gate('group-0k')
        with base.captured_logs() as logs:
            self.tick_after(INTERVAL)
        self.assertSuspended(self.key, 'gate_changed')
        self.assertIn('access suspended provider=corp reason=gate_changed', logs.getvalue())
        self.tick_after(INTERVAL)                       # the same gate again: still no proof
        self.assertSuspended(self.key, 'gate_changed')
        self.write_providers()
        self.restart()
        self.tick_after(INTERVAL)
        self.assertTrue(self.works_fresh(self.key))
        self.leave_group()                              # and now it is proof again
        self.tick_after(INTERVAL)
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_a_loss_is_proof_again_after_a_confirmation_under_the_new_gate(self):
        self.change_gate('group-new')
        self.corp.people['alice']['groups'] = ['group-new']
        self.tick_after(INTERVAL)
        self.assertTrue(self.works_fresh(self.key))
        self.leave_group()
        self.tick_after(INTERVAL)
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_a_refused_sign_in_under_a_changed_gate(self):
        self.change_gate('group-0k')
        self.callback('corp', client=self.browser())
        self.assertSuspended(self.key, 'gate_changed')

    def test_the_order_of_the_gate_in_the_file_does_not_matter(self):
        def reorder(entries):
            entries[1]['gate'].reverse()
            entries[1]['gate'][0]['contains_any'].reverse()
        self.write_providers(reorder)
        self.restart()
        self.leave_group()
        self.tick_after(INTERVAL)
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_a_key_made_at_the_moment_of_the_suspension_does_not_wake_up_later(self):
        # nobody was shown it, so nobody could tell it from a stolen one
        real = keys.KeyStore.issue

        def suspend_after(store, *args, **kwargs):
            key = real(store, *args, **kwargs)
            self.rechecks.sign_in_refused(ALICE, {'sub': 'alice', 'tid': base.TENANT})
            return key
        form = {'csrf': self.csrf(self.client), 'name': 'late', 'end': '30', 'zone': 'UTC'}
        with mock.patch.object(keys.KeyStore, 'issue', suspend_after):
            answer = self.client.post('/keys', data=form)
        self.assertEqual((answer.status_code, answer.headers['location']), (303, '/'))
        self.assertEqual([r.status(self.clock()) for r in self.store.list()],
                         ['suspended', 'revoked'])

    def test_an_owner_whose_gate_was_never_recorded(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DELETE FROM owner_rechecks')            # as from before the re-check
        self.refused_sign_in()
        self.assertSuspended(self.key, 'gate_unconfirmed')


# ---- the provider cannot be asked ---------------------------------------------------------------

class ProviderTroubleTest(RecheckCase):
    def setUp(self):
        super().setUp()
        self.sign_in('corp')
        self.key = self.new_key()
        self.tick_after(INTERVAL)

    def run_for(self, seconds, step=15 * MINUTE):
        end = self.clock.now + seconds
        while self.clock.now < end:
            self.tick_after(step)

    def test_down_for_less_than_the_grace_period_changes_nothing(self):
        for trouble in ('connect', 503, 429):
            with self.subTest(trouble=trouble):
                self.corp.trouble = trouble
                self.run_for(GRACE - 2 * HOUR)
                self.assertTrue(self.works_fresh(self.key))
                self.corp.trouble = None
                self.run_for(HOUR)
                self.assertTrue(self.works_fresh(self.key))
                self.assertIsNone(self.row()['reason'])
        self.assertEqual(self.trail('access_suspended', 'key_revoked'), [])

    def test_down_for_longer_suspends_and_a_later_check_resumes(self):
        self.corp.trouble = 'connect'
        self.run_for(GRACE + HOUR)
        self.assertFalse(self.works_fresh(self.key))
        self.assertFalse(self.signed_in())
        record = self.store.list()[0]
        self.assertEqual((record.status(self.clock()), record.revoked), ('suspended', None))
        self.run_for(HOUR)
        self.assertEqual(self.trail('access_suspended'), [
            ('recheck', 'access_suspended', 'corp:alice', {'reason': 'provider_unavailable'})])
        self.corp.trouble = None
        self.run_for(HOUR)
        self.assertTrue(self.works_fresh(self.key))
        self.assertEqual(len(self.trail('access_resumed')), 1)
        self.assertEqual(self.trail('key_revoked'), [])

    def test_a_grace_period_shorter_than_a_session_ends_the_session_too(self):
        self.restart(recheck_grace_hours=2)
        self.sign_in('corp')
        self.corp.trouble = 'connect'
        self.run_for(2 * HOUR - 15 * MINUTE)
        self.assertTrue(self.signed_in())
        self.run_for(15 * MINUTE)
        self.assertFalse(self.signed_in())

    def test_the_gateway_suspends_by_itself_when_the_account_service_is_gone(self):
        self.later(GRACE - 1)
        self.assertTrue(self.works(self.key))         # now cached: the time still counts
        self.later(1)
        self.assertFalse(self.works(self.key))

    def test_a_service_that_was_stopped_for_days_asks_before_it_calls_anyone_suspended(self):
        self.later(GRACE + DAY)
        self.restart()
        self.rechecks.tick()
        self.assertTrue(self.works_fresh(self.key))
        self.assertEqual(self.trail('access_suspended'), [])

    def test_an_expired_client_secret_is_our_problem_and_revokes_nobody(self):
        self.corp.client_secret = 'rotated-at-the-provider'
        self.run_for(DAY)
        self.assertTrue(self.works_fresh(self.key))
        self.run_for(GRACE)
        self.assertEqual(self.store.list()[0].status(self.clock()), 'suspended')
        self.assertEqual(self.trail('key_revoked'), [])

    def test_the_provider_is_asked_less_and_less_often_while_it_is_down(self):
        self.corp.trouble = 503
        before = len(self.corp.token_requests())
        self.run_for(6 * HOUR, step=recheck.TICK_S)
        asked = len(self.corp.token_requests()) - before
        self.assertGreater(asked, 6 * HOUR / recheck.BACKOFF_MAX_S - 6)
        self.assertLess(asked, 6 * HOUR / recheck.BACKOFF_MAX_S + 6)

    def test_an_owner_whose_refresh_always_fails_does_not_block_the_others(self):
        bob = self.other_browser('corp', 'bob')
        his = self.new_key(bob)
        self.corp.refuses['alice'] = 'server_is_confused_about_alice'
        self.run_for(2 * HOUR, step=recheck.TICK_S)     # alice is due, and failing, all along
        self.leave_group('bob')
        self.run_for(2 * HOUR, step=recheck.TICK_S)
        self.assertFalse(self.works_fresh(his))
        self.assertTrue(self.works_fresh(self.key))

    def test_a_suspended_key_can_still_be_revoked(self):
        self.later(GRACE)
        self.assertFalse(self.works_fresh(self.key))
        gone = self.client.post('/app/revoke', headers={'Authorization': 'Bearer ' + self.key})
        self.assertEqual(gone.status_code, 204)
        self.assertEqual(self.store.list()[0].status(self.clock()), 'revoked')

    def test_keyctl_revokes_the_suspended_keys_of_an_owner(self):
        self.later(GRACE)
        self.assertEqual(self.keyctl('revoke', '--owner', 'corp:alice')[0], 0)
        self.assertEqual(self.status(), 'revoked')

    def test_keyctl_resumes_a_suspended_owner_for_a_limited_time(self):
        resume = ('resume', '--owner', 'corp:alice')
        self.assertEqual(self.keyctl(*resume), (1, 'corp:alice is not suspended\n'))
        self.assertEqual(self.keyctl('resume', '--owner', 'corp:nobody')[0], 1)
        self.assertEqual(self.keyctl(*resume, '--days', '0')[0], 2)
        self.corp.trouble = 'connect'
        self.run_for(GRACE + HOUR)
        self.assertIn('suspended', self.keyctl('list')[1])
        code, text = self.keyctl(*resume, '--days', '2')
        self.assertEqual(code, 0, text)
        self.run_for(2 * DAY - HOUR)
        self.assertTrue(self.works_fresh(self.key))
        self.run_for(2 * HOUR)
        self.assertFalse(self.works_fresh(self.key))            # not for ever
        self.assertEqual([(a, act) for a, act, *_ in
                          self.trail('access_suspended', 'access_resumed')],
                         [('recheck', 'access_suspended'), ('keyctl', 'access_resumed'),
                          ('recheck', 'access_suspended')])


# ---- answers that say nothing certain about the person --------------------------------------------

class NoVerdictTest(RecheckCase):
    def setUp(self):
        super().setUp()
        self.sign_in('corp')
        self.key = self.new_key()

    def assertOnlySuspendedAfterGrace(self, reason):
        started = self.clock.now
        self.tick_after(INTERVAL)
        self.assertEqual(self.row()['reason'], reason)
        while self.clock.now < started + GRACE - INTERVAL:
            self.tick_after(INTERVAL)
        self.assertTrue(self.works_fresh(self.key))
        self.tick_after(2 * INTERVAL)
        self.assertFalse(self.works_fresh(self.key))
        self.assertEqual([d for *_, d in self.trail('access_suspended')], [{'reason': reason}])
        self.assertEqual(self.trail('key_revoked'), [])

    def test_group_overage_is_neither_a_pass_nor_a_loss(self):
        self.corp.people['alice'] = {
            'sub': 'alice', 'tid': base.TENANT, '_claim_names': {'groups': 'src1'},
            '_claim_sources': {'src1': {'endpoint': 'https://graph.idp.test/x'}}}
        self.assertOnlySuspendedAfterGrace('overage')

    def test_the_short_form_of_overage(self):
        self.corp.people['alice'] = {'sub': 'alice', 'tid': base.TENANT, 'hasgroups': True}
        self.assertOnlySuspendedAfterGrace('overage')

    def test_overage_does_not_excuse_another_gate(self):
        self.corp.people['alice'] = {'sub': 'alice', 'tid': base.OTHER_TENANT, 'hasgroups': True}
        self.tick_after(INTERVAL)
        self.assertFalse(self.works_fresh(self.key))
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_overage_at_sign_in_is_refused_and_revokes_nothing(self):
        denied = self.callback('corp', client=self.browser(), claims={
            'sub': 'alice', 'tid': base.TENANT, 'hasgroups': True})
        self.assertEqual(denied.status_code, 403)
        self.assertTrue(self.works_fresh(self.key))

    def test_interaction_required(self):
        self.corp.refuses['alice'] = 'interaction_required'
        self.assertOnlySuspendedAfterGrace('interaction')

    def test_no_id_token_in_the_answer(self):
        self.corp.refresh_omits_id_token = True
        self.assertOnlySuspendedAfterGrace('no_id_token')

    def test_an_id_token_that_does_not_verify(self):
        self.corp.signing_key = fake.OTHER_KEY
        self.assertOnlySuspendedAfterGrace('invalid_token')

    def test_an_id_token_about_somebody_else(self):
        self.corp.people['alice'] = {'sub': 'bob', 'tid': base.TENANT, 'groups': [base.GROUP_OK]}
        self.assertOnlySuspendedAfterGrace('invalid_token')

    def test_a_nonce_in_a_refreshed_token_must_be_the_original(self):
        self.corp.refresh_extra = {'nonce': 'another'}
        self.tick_after(INTERVAL)
        self.assertEqual(self.row()['reason'], 'invalid_token')
        location = self.browser().get('/login/corp').headers['location']     # a new sign-in ...
        nonce = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)['nonce'][0]
        client = self.browser()
        with mock.patch.object(accounts_app.secrets, 'token_urlsafe', lambda n=32: nonce):
            self.sign_in('corp', client=client)
        self.corp.refresh_extra = {'nonce': nonce}                      # ... whose nonce we know
        self.tick_after(INTERVAL)
        self.assertIsNone(self.row()['reason'])

    def test_the_page_asks_for_a_new_sign_in_and_that_ends_it(self):
        self.assertNotIn('Please sign in again', self.client.get('/keys').text)
        self.corp.refuses['alice'] = 'interaction_required'
        self.tick_after(INTERVAL)
        page = self.client.get('/keys').text
        self.assertIn('Please sign in again before', page)
        self.assertIn('href="/login/corp"', page)
        del self.corp.refuses['alice']
        self.sign_in('corp')
        self.assertNotIn('Please sign in again', self.client.get('/keys').text)


# ---- rotation: a crash at each step -------------------------------------------------------------

class CrashTest(RecheckCase):
    def setUp(self):
        super().setUp()
        self.sign_in('corp')
        self.key = self.new_key()

    def crash_in(self, owner, name, after=False):
        """One round in which the process dies in `owner.name` (before it does anything, or
        `after`); then a new process."""
        real = getattr(owner, name)

        def die(*args, **kwargs):
            if after:
                real(*args, **kwargs)
            raise Crash()
        with mock.patch.object(owner, name, die):       # a function, so it is bound like the real one
            with self.assertRaises(Crash):
                self.tick_after(INTERVAL)
        self.later(recheck.LEASE_S)
        self.restart()

    def assertCheckedAgain(self):
        self.rechecks.tick()
        row = self.row()
        self.assertEqual((row['reason'], row['lease']), (None, None))
        self.assertTrue(self.works_fresh(self.key))
        self.tick_after(INTERVAL)                       # and the stored token is the live one
        self.assertTrue(self.works_fresh(self.key))
        self.assertIsNone(self.row()['reason'])

    def test_before_the_request(self):
        self.crash_in(oidc.OidcClient, 'refresh')
        self.assertCheckedAgain()

    def test_between_the_providers_answer_and_storing_the_new_token(self):
        self.crash_in(oidc.OidcClient, 'refresh', after=True)
        self.rechecks.tick()
        # the old token is dead: that proves nothing about the person, so nothing is revoked
        self.assertSuspended(self.key, 'refused')
        self.sign_in('corp')                            # and it is not for ever
        self.assertTrue(self.works_fresh(self.key))
        self.tick_after(INTERVAL)
        self.assertEqual(len(self.trail('access_resumed')), 1)
        self.assertTrue(self.works_fresh(self.key))

    def test_the_same_with_a_provider_that_does_not_rotate(self):
        self.corp.rotates = False
        self.crash_in(oidc.OidcClient, 'refresh', after=True)
        self.assertCheckedAgain()

    def test_an_answer_that_never_arrives_is_the_same_as_a_crash(self):
        self.corp.trouble = 'lost'
        self.tick_after(INTERVAL)
        self.corp.trouble = None
        self.assertTrue(self.signed_in())
        self.tick_after(recheck.BACKOFF_FIRST_S)
        self.assertEqual(self.store.list()[0].status(self.clock()), 'suspended')
        self.assertFalse(self.signed_in())              # the session has hours left, and ends
        self.assertEqual(self.trail('key_revoked'), [])

    def test_after_the_new_token_is_stored(self):
        self.crash_in(oidc.OidcClient, 'verify')
        self.assertCheckedAgain()

    def test_when_the_verdict_is_about_to_be_carried_out(self):
        self.leave_group()
        self.crash_in(recheck.Rechecks, '_end')
        self.rechecks.tick()
        self.assertFalse(self.works_fresh(self.key))
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_between_the_revocation_and_the_audit_log(self):
        self.leave_group()
        self.crash_in(recheck.Rechecks, 'flush_events')
        self.assertFalse(self.works_fresh(self.key))
        # the new process wrote it down when it started, and does not write it again
        self.rechecks.tick()
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])
        self.assertEqual(len(self.trail('access_ended')), 1)

    def test_an_audit_log_that_cannot_be_written_delays_the_record_and_not_the_revocation(self):
        self.leave_group()
        with mock.patch.object(self.rechecks._ledger, 'audit',
                               side_effect=sqlite3.OperationalError('locked')):
            self.tick_after(INTERVAL)
        self.assertFalse(self.works_fresh(self.key))
        self.tick_after(recheck.LEASE_S)
        self.assertEqual(self.revoked(), [('key:1', 'gate_lost')])

    def test_a_restored_backup_revokes_nobody(self):
        saved = os.path.join(self.tmp, 'backup.db')

        def copy(source, target):
            with closing(sqlite3.connect(source)) as a, closing(sqlite3.connect(target)) as b:
                a.backup(b)
        copy(self.db, saved)
        for _ in range(5):
            self.tick_after(INTERVAL)
        copy(saved, self.db)
        self.restart()
        self.rechecks.tick()
        self.assertEqual(self.trail('key_revoked'), [])
        self.assertEqual(self.store.list()[0].status(self.clock()), 'suspended')


# ---- several processes, and results that come too late --------------------------------------------

class ConcurrencyTest(RecheckCase):
    def setUp(self):
        super().setUp()
        self.sign_in('corp')
        self.key = self.new_key()

    def second(self):
        """Another replica on the same database."""
        return accounts_app.create_app(
            self.settings(), http_client=fake.http_client(*self.idps.values()),
            clock=self.clock, background=False).state.rechecks

    def test_a_second_process_does_not_refresh_the_same_owner_meanwhile(self):
        other = self.second()
        self.corp.on_refresh = lambda: other.tick()
        self.tick_after(INTERVAL)
        self.assertEqual(self.corp.refreshes, ['alice'])
        self.assertTrue(self.works_fresh(self.key))

    def test_a_restart_does_not_repeat_a_check(self):
        self.tick_after(INTERVAL)
        self.restart()
        self.rechecks.tick()
        self.assertEqual(self.corp.refreshes, ['alice'])

    def test_a_sign_in_during_a_check_wins_over_its_result(self):
        # the old token is refused while the person is signing in: the refusal is out of date
        self.corp.refuses['alice'] = 'invalid_grant'
        fresh = self.browser()
        self.corp.on_refresh = lambda: self.sign_in('corp', client=fresh)
        self.tick_after(INTERVAL)
        self.assertTrue(self.works_fresh(self.key))
        self.assertTrue(self.signed_in(fresh))
        self.assertEqual(self.trail('key_revoked'), [])

    def test_a_sign_in_wins_also_when_the_loss_is_already_being_judged(self):
        self.leave_group()
        real = oidc.OidcClient.verify

        def verify(client, provider, token, nonce, refreshed=False):
            claims = real(client, provider, token, nonce, refreshed)
            if refreshed:                               # back in the group, and signing in now
                self.sign_in('corp', client=self.browser())
            return claims
        with mock.patch.object(oidc.OidcClient, 'verify', verify):
            self.later(INTERVAL)
            self.rechecks.tick()
        self.assertTrue(self.works_fresh(self.key))
        self.assertEqual(self.trail('key_revoked'), [])

    def test_a_lease_that_ran_out_makes_the_late_result_void(self):
        other = self.second()

        def stall():
            self.corp.on_refresh = None
            self.later(recheck.LEASE_S)
            other.tick()                                # takes over, and rotates the token
        self.corp.on_refresh = stall
        self.tick_after(INTERVAL)
        self.assertEqual(self.trail('key_revoked'), [])


# ---- owners from before, sign-out, switching it off -------------------------------------------------

class LifecycleTest(RecheckCase):
    def test_owners_from_before_get_a_deadline_and_are_told(self):
        self.write_plain_providers()
        self.restart()
        self.sign_in('corp')
        key = self.new_key()
        self.write_providers()                          # the new version, switched on
        self.restart()
        self.sign_in('corp', 'bob', client=self.browser())
        with closing(sqlite3.connect(self.db)) as db:
            limit = db.execute("SELECT valid_until FROM owner_access WHERE subject = 'alice'"
                               ).fetchone()[0]
        self.assertEqual(limit, int(self.clock() + FIRST))
        self.assertEqual(self.store.sign_in_by(ALICE), limit)
        self.restart()                                 # the deadline does not move
        self.tick_after(FIRST - 1)
        self.assertEqual(self.store.sign_in_by(ALICE), limit)
        self.assertTrue(self.works_fresh(key))
        self.tick_after(1)
        self.assertFalse(self.works_fresh(key))
        self.assertEqual(self.trail('access_suspended')[-1][2:],
                         ('corp:alice', {'reason': 'first_sign_in'}))
        self.sign_in('corp')
        self.assertTrue(self.works_fresh(key))

    def write_plain_providers(self):
        self.write_providers(lambda entries: [e.pop('recheck', None) for e in entries])

    def test_the_page_tells_an_owner_from_before(self):
        self.write_plain_providers()
        self.restart()
        self.sign_in('corp')
        self.new_key()
        cookie = self.client.cookies.get(base.COOKIE)
        self.write_providers()
        self.restart()
        self.client.cookies.set(base.COOKIE, cookie, domain='accounts.example.test', path='/')
        self.assertIn('Please sign in again before', self.client.get('/keys').text)

    def test_the_notice_and_a_suspended_key_in_zh_tw(self):
        zh = {'accept-language': 'zh-TW'}
        self.corp.scopes_supported = ['openid']                 # no refresh token: the notice
        self.sign_in('corp')
        self.new_key()
        page = self.client.get('/keys', headers=zh).text
        self.assertIn('請在 2027-01-18 12:00（UTC）之前重新登入。', page)
        self.assertIn('>重新登入</a>', page)
        admins_mod = base.admins_mod.Admins(self.db)
        admins_mod.grant('entra', 'root')
        self.later(GRACE)
        admin = self.sign_in('entra', 'root', client=self.browser())
        self.assertIn('已暫停', admin.get('/admin', headers=zh).text)

    def test_the_gateway_tells_the_app_that_a_sign_in_is_wanted(self):
        self.sign_in('corp')
        key = self.new_key()
        app = gateway_app.create_app(gateway_config.Settings(
            _env_file=None, backend='fake', key_db=self.db,
            key_file=os.path.join(self.tmp, 'absent')), backends.FakeBackend(), clock=self.clock)
        client = base.TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)

        def header():
            self.later(keys.CACHE_TTL_S)                        # past the gateway's key cache
            reply = client.post('/v1/audio/transcriptions', files={'file': ('a.wav', b'RIFF')},
                                headers={'Authorization': 'Bearer ' + key})
            self.assertEqual(reply.status_code, 200, reply.text)
            return reply.headers.get('x-whispernib-sign-in-by')
        self.assertIsNone(header())                             # everything is well: no header
        self.corp.refuses['alice'] = 'interaction_required'
        self.tick_after(INTERVAL)
        self.assertEqual(header(), '2027-01-18T12:00:00Z')
        del self.corp.refuses['alice']
        self.corp.people['alice'] = {'sub': 'alice', 'tid': base.TENANT, 'hasgroups': True}
        self.tick_after(INTERVAL)
        self.assertIsNone(header())                             # a sign-in would not help here
        del self.corp.people['alice']
        self.sign_in('corp')
        self.assertIsNone(header())

    def test_a_provider_that_gives_no_refresh_token(self):
        self.corp.scopes_supported = ['openid']
        self.sign_in('corp')
        key = self.new_key()
        self.assertIn('Please sign in again before', self.client.get('/keys').text)
        self.tick_after(GRACE - 1)
        self.assertTrue(self.works_fresh(key))
        self.tick_after(1)
        self.assertFalse(self.works_fresh(key))

    def test_sign_out_ends_every_session_and_keeps_the_token_while_there_are_keys(self):
        phone = self.sign_in('corp', client=self.browser())
        self.sign_in('corp')
        key = self.new_key()
        copied = self.client.cookies.get(base.COOKIE)
        self.client.post('/logout', data={'csrf': self.csrf(self.client)})
        self.assertFalse(self.signed_in(phone))
        self.client.cookies.set(base.COOKIE, copied, domain='accounts.example.test', path='/')
        self.assertFalse(self.signed_in())
        self.assertIsNotNone(self.row()['token'])
        self.tick_after(INTERVAL)
        self.assertTrue(self.works_fresh(key))
        self.store.revoke(1)                            # by keyctl, say
        self.rechecks.tick()
        self.assertIsNone(self.row())

    def test_sign_out_without_keys_deletes_the_token(self):
        self.sign_in('corp')
        self.assertIsNotNone(self.row()['token'])
        self.client.post('/logout', data={'csrf': self.csrf(self.client)})
        self.assertIsNone(self.row())

    def test_a_session_that_ended_by_itself_without_keys_deletes_the_token(self):
        self.sign_in('corp')
        self.tick_after(8 * HOUR - 60)
        self.assertIsNotNone(self.row())
        self.tick_after(60 + recheck.SESSION_SLACK_S)
        self.assertIsNone(self.row())

    def test_sign_out_elsewhere_keeps_its_old_meaning(self):
        phone = self.sign_in('entra', client=self.browser())
        self.sign_in('entra')
        self.client.post('/logout', data={'csrf': self.csrf(self.client)})
        self.assertTrue(self.signed_in(phone))

    def test_switching_it_off_lifts_the_limit_and_deletes_the_tokens(self):
        self.sign_in('corp')
        key = self.new_key()
        self.write_plain_providers()
        self.restart(token_key_file=None)
        self.assertIsNone(self.row())
        self.later(29 * DAY)
        self.assertTrue(self.works_fresh(key))

    def suspended_alice(self):
        self.sign_in('corp')
        key = self.new_key()
        self.corp.refuses['alice'] = 'invalid_grant'
        self.tick_after(INTERVAL)
        self.assertSuspended(key, 'refused')
        return key

    def test_switching_it_off_does_not_give_a_suspended_owner_access(self):
        key = self.suspended_alice()
        self.write_plain_providers()
        self.restart(token_key_file=None)
        self.assertSuspended(key, 'refused')
        self.restart(token_key_file=None)                       # nor does another start
        self.assertSuspended(key, 'refused')
        denied = self.callback('corp', client=self.browser(), claims={
            'sub': 'alice', 'tid': base.TENANT, 'groups': ['other']})
        self.assertEqual(denied.status_code, 403)
        self.assertSuspended(key, 'refused')
        self.sign_in('corp')                                    # passes the gate
        self.assertTrue(self.signed_in())
        self.assertTrue(self.works_fresh(key))
        self.assertEqual(len(self.trail('access_resumed')), 1)
        self.later(28 * DAY)
        self.assertTrue(self.works_fresh(key))                  # and there is no limit left

    def test_off_and_on_again_gives_a_suspended_owner_no_new_time(self):
        key = self.suspended_alice()
        self.write_plain_providers()
        self.restart(token_key_file=None)
        self.write_providers()
        self.restart()
        self.rechecks.tick()
        self.assertSuspended(key, 'refused')
        self.sign_in('corp')
        self.assertTrue(self.works_fresh(key))
        self.tick_after(INTERVAL)

    def test_a_suspended_owner_without_keys_stays_suspended(self):
        self.suspended_alice()
        self.store.revoke(1)
        self.tick_after(DAY)                                    # the row is retired
        self.assertIsNone(self.row())
        late = self.store.issue(ALICE, 'by an administrator')
        self.rechecks.tick()
        self.assertFalse(self.works_fresh(late))

    def test_a_provider_that_is_taken_out_of_the_file(self):
        key = self.suspended_alice()
        his = self.new_key(self.other_browser('corp', 'bob'))
        self.write_providers(lambda entries: entries.pop(1))
        self.restart(token_key_file=None)
        self.assertEqual(self.client.get('/login/corp').status_code, 404)   # no way to sign in
        self.assertTrue(self.works_fresh(his))                  # had access: keeps it
        self.assertFalse(self.works_fresh(key))
        self.assertEqual(self.keyctl('resume', '--owner', 'corp:alice')[0], 0)
        self.assertTrue(self.works_fresh(key))
        self.assertEqual(self.keyctl('revoke', '--owner', 'corp:bob')[0], 0)
        self.assertFalse(self.works_fresh(his))

    def test_the_scope_is_asked_for_only_where_the_provider_knows_it(self):
        def scope():
            query = urllib.parse.urlsplit(self.browser().get('/login/corp').headers['location'])
            return urllib.parse.parse_qs(query.query)['scope'][0].split()
        self.assertEqual(scope(), ['openid', 'offline_access'])
        self.corp.scopes_supported = ['openid', 'profile']      # as GitLab: it would refuse it
        self.corp.always_refresh = True
        self.assertEqual(scope(), ['openid'])
        self.sign_in('corp')
        self.assertIsNotNone(self.row()['token'])
        self.tick_after(INTERVAL)
        self.assertIsNone(self.row()['reason'])

    def test_a_gateway_that_opens_an_old_database_first(self):
        old = os.path.join(self.tmp, 'old.db')
        keys.KeyStore(old).issue(('corp', 'alice'), 'x')
        with closing(sqlite3.connect(old)) as db, db:
            db.execute('DROP TABLE owner_access')
        store = keys.KeyStore(old, create=False)
        self.assertEqual(store.list()[0].status(self.clock()), 'active')


# ---- secrets ----------------------------------------------------------------------------------

class SecretsTest(RecheckCase):
    def files(self):
        """Every byte of the database and its write-ahead log."""
        found = b''
        for name in os.listdir(self.tmp):
            if name.startswith('keys.db'):
                with open(os.path.join(self.tmp, name), 'rb') as f:
                    found += f.read()
        return found

    def test_no_token_in_clear_in_the_database_a_log_or_the_audit_trail(self):
        seen = set()
        with base.captured_logs() as logs:
            self.sign_in('corp')
            self.new_key()
            for trouble in (None, None, 'connect', 503, None):
                seen |= set(self.corp.refresh_tokens)
                self.corp.trouble = trouble
                self.tick_after(INTERVAL)
            seen |= set(self.corp.refresh_tokens)
            self.corp.refuses['alice'] = 'invalid_grant'
            with mock.patch.object(self.rechecks._box, 'open', side_effect=RuntimeError):
                self.tick_after(INTERVAL)
            self.tick_after(recheck.LEASE_S)
        self.assertGreaterEqual(len(seen), 3)
        data = self.files()
        self.assertIn(b'alice', data)                  # the search does find what is there
        text = logs.getvalue()
        self.assertIn('re-check provider=corp', text)
        audit = repr(self.accounting.audit_rows())
        for secret in seen | {KEY_A, base.SECRET + '-corp', 'REFRESH-'}:
            self.assertNotIn(secret.encode(), data)
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, audit)

    def test_repr_shows_no_token(self):
        self.assertNotIn('REFRESH', repr(oidc.Tokens('ID-REFRESH', 'REFRESH')))

    def test_a_deleted_token_leaves_no_bytes_behind(self):
        self.sign_in('corp')
        sealed = self.row()['token'].encode()
        self.assertIn(sealed, self.files())
        self.client.post('/logout', data={'csrf': self.csrf(self.client)})
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        self.assertNotIn(sealed, self.files())

    def test_a_token_moved_to_another_owner_does_not_open(self):
        self.sign_in('corp')
        self.other_browser('corp', 'bob')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE owner_rechecks SET token = (SELECT token FROM owner_rechecks "
                       "WHERE subject = 'bob') WHERE subject = 'alice'")
        self.tick_after(INTERVAL)
        self.assertEqual(self.corp.refreshes, ['bob'])
        self.assertEqual(self.row()['reason'], 'token_unreadable')

    def test_a_changed_token_does_not_open(self):
        box = tokenbox.TokenBox([KEY_A])
        sealed = box.seal(ALICE, 'token', 'nonce')
        self.assertEqual(box.open(ALICE, sealed), ('token', 'nonce'))
        self.assertNotEqual(box.seal(ALICE, 'token', 'nonce'), sealed)      # a fresh nonce
        raw = bytearray(base64.b64decode(sealed[3:]))
        for place in (0, 15, len(raw) - 1):
            changed = bytearray(raw)
            changed[place] ^= 1
            with self.assertRaises(tokenbox.SealError):
                box.open(ALICE, 'v1.' + base64.b64encode(changed).decode())
        for bad in ('', 'v1.', 'v2.' + sealed[3:], 'v1.!!'):
            with self.assertRaises(tokenbox.SealError):
                box.open(ALICE, bad)

    def test_changing_the_key(self):
        self.sign_in('corp')
        key = self.new_key()
        self.key_lines = [KEY_B, KEY_A]
        self.restart()
        self.key_lines = [KEY_B]                        # after ONE start the old key can go
        self.restart()
        self.tick_after(INTERVAL)
        self.assertIsNone(self.row()['reason'])
        self.assertTrue(self.works_fresh(key))

    def test_a_lost_key_file_keeps_the_tokens_and_the_right_one_repairs_it(self):
        self.sign_in('corp')
        key = self.new_key()
        self.key_lines = [KEY_B]
        self.restart()
        self.tick_after(INTERVAL)
        self.assertEqual(self.row()['reason'], 'token_unreadable')
        self.assertTrue(self.works_fresh(key))
        self.key_lines = [KEY_A]
        self.restart()
        self.tick_after(INTERVAL)
        self.assertIsNone(self.row()['reason'])


# ---- configuration and the thread -----------------------------------------------------------------

class ConfigurationTest(RecheckCase):
    def refused(self, **over):
        with self.assertRaises(keys.KeyConfigError) as caught:
            self.make_app(**over)
        return str(caught.exception)

    def test_a_key_file_is_required_and_checked(self):
        self.assertIn('token_key_file', self.refused(token_key_file=None))
        self.refused(token_key_file=os.path.join(self.tmp, 'absent'))
        for lines in ([], ['short'], [KEY_A, 'not base64!'], [KEY_A[:-4]]):
            self.key_lines = lines
            text = self.refused()
            self.assertIn('32 bytes in base64', text)
            self.assertFalse([line for line in lines if line in text])

    def test_nonsense_times_are_refused(self):
        self.refused(recheck_interval_minutes=0)
        self.refused(recheck_interval_minutes=2000)
        self.refused(recheck_grace_hours=1)
        self.refused(recheck_first_sign_in_days=0)

    def test_recheck_must_be_a_boolean(self):
        self.write_providers(lambda entries: entries[1].update(recheck='yes'))
        self.assertIn('recheck', self.refused())

    def test_it_is_off_by_default(self):
        self.write_providers(lambda entries: [e.pop('recheck', None) for e in entries])
        self.assertFalse(any(p.recheck for p in
                             config.load_providers(self.providers_file).values()))
        self.make_app(token_key_file=None)              # and then no key file is needed


class WorkerThreadTest(RecheckCase):
    def test_the_service_runs_the_checks_by_itself(self):
        self.sign_in('corp')
        key = self.new_key()
        self.leave_group()
        self.later(INTERVAL)
        app = accounts_app.create_app(
            self.settings(), http_client=fake.http_client(*self.idps.values()), clock=self.clock)
        with base.TestClient(app, base_url=base.PUBLIC):
            wait_support.assert_within(self, lambda: not self.works_fresh(key),
                                       'the key to be refused', pump=wait_support.sleep_pump)
            thread = app.state.rechecks._thread
        self.assertFalse(thread.is_alive())

    def test_a_failed_round_does_not_end_the_thread(self):
        rounds = []

        def tick():
            rounds.append(1)
            raise RuntimeError('unexpected')
        rechecks = self.rechecks
        with mock.patch.object(rechecks, 'tick', tick), \
                mock.patch.object(recheck, 'TICK_S', 0.01):
            rechecks.start()
            self.addCleanup(rechecks.stop)
            wait_support.assert_within(self, lambda: len(rounds) >= 3, 'three rounds',
                                       pump=wait_support.sleep_pump)
            rechecks.stop()

    def test_without_a_rechecked_provider_there_is_no_thread(self):
        self.write_providers(lambda entries: [e.pop('recheck', None) for e in entries])
        self.make_app()
        self.rechecks.start()
        self.assertIsNone(self.rechecks._thread)


if __name__ == '__main__':
    unittest.main()
