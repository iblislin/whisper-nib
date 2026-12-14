# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one-time authorization codes of the app's browser sign-in (server/accounts/app_codes.py, #48
task S3): issued after the person agrees on the consent page, redeemed once, within 60 seconds,
by the app that holds the PKCE verifier. Only the SHA-256 of a code is stored.

Without the account service's dependencies (server/requirements-dev.txt) this module skips at
class level (a module-level SkipTest would crash tools/run_tests_parallel.py); CI's gateway-unit
job sets REQUIRE_GATEWAY_DEPS=1.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_accounts_app_codes -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import os
import sqlite3
import sys
import tempfile
import threading
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MISSING = None
try:
    from accounts import app_codes, oidc
except ImportError as _missing:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = ('account service dependencies missing (%s); install server/requirements-dev.txt, '
               'see the module docstring' % _missing.name)

NOON = 1_800_000_000 - (1_800_000_000 % 86400) + 12 * 3600
OWNER = ('entra', 'alice')
VERIFIER = 'v' * 43                       # the shortest verifier RFC 7636 allows
REDIRECT = 'http://127.0.0.1:49152/callback'


class Clock:
    def __init__(self, now=float(NOON)):
        self.now = now

    def __call__(self):
        return self.now


@unittest.skipIf(MISSING, MISSING)
class AppCodesCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = os.path.join(self._tmp.name, 'keys.db')
        self.clock = Clock()
        self.codes = app_codes.AppCodes(self.db, clock=self.clock)

    def issue(self, verifier=VERIFIER, redirect=REDIRECT, owner=OWNER, device='DESKTOP-01'):
        return self.codes.issue(owner, oidc.pkce_challenge(verifier), redirect, device)

    def rows(self):
        with sqlite3.connect(self.db) as db:
            return db.execute('SELECT hash, challenge, redirect_uri, owner_provider, '
                              'owner_subject, device_name, created, expires, used, key_id '
                              'FROM app_codes').fetchall()


class IssueAndRedeemTest(AppCodesCase):
    def test_a_code_is_redeemed_with_the_right_verifier(self):
        code = self.issue()
        grant = self.codes.redeem(code, VERIFIER, REDIRECT)
        self.assertIsInstance(grant, app_codes.Grant)
        self.assertEqual((grant.owner, grant.device_name), (OWNER, 'DESKTOP-01'))

    def test_only_the_hash_of_the_code_is_stored(self):
        code = self.issue()
        self.assertGreaterEqual(len(code), 43)             # secrets.token_urlsafe(32)
        self.assertEqual(self.rows()[0][0], hashlib.sha256(code.encode('ascii')).hexdigest())
        for suffix in ('', '-wal', '-shm'):                # the file and its write-ahead log
            path = self.db + suffix
            if os.path.exists(path):
                with open(path, 'rb') as f:
                    self.assertNotIn(code.encode('ascii'), f.read(), path)

    def test_the_code_lives_60_seconds(self):
        self.issue()
        created, expires = self.rows()[0][6:8]
        self.assertEqual((created, expires - created), (NOON, 60))
        self.assertEqual(app_codes.CODE_TTL_S, 60)

    def test_two_codes_differ(self):
        self.assertNotEqual(self.issue(), self.issue())

    def test_a_second_redeem_is_refused_and_names_the_key_the_first_one_got(self):
        code = self.issue()
        grant = self.codes.redeem(code, VERIFIER, REDIRECT)
        self.codes.attach_key(grant.code_hash, 41)
        again = self.codes.redeem(code, VERIFIER, REDIRECT)
        self.assertIsInstance(again, app_codes.Refusal)
        self.assertEqual((again.error, again.reused_key_id), ('invalid_grant', 41))

    def test_a_reuse_before_a_key_was_attached_names_no_key(self):
        code = self.issue()
        self.codes.redeem(code, VERIFIER, REDIRECT)
        again = self.codes.redeem(code, VERIFIER, REDIRECT)
        self.assertEqual((again.error, again.reused_key_id), ('invalid_grant', None))

    def test_an_expired_code_is_refused(self):
        code = self.issue()
        self.clock.now = NOON + 60                         # the instant it expires
        self.assertIsInstance(self.codes.redeem(code, VERIFIER, REDIRECT), app_codes.Refusal)
        code = self.issue()
        self.clock.now = NOON + 60 + 61
        refusal = self.codes.redeem(code, VERIFIER, REDIRECT)
        self.assertEqual(refusal.error, 'invalid_grant')
        self.assertIsNone(refusal.reused_key_id)

    def test_a_code_is_good_up_to_its_last_second(self):
        code = self.issue()
        self.clock.now = NOON + 59
        self.assertIsInstance(self.codes.redeem(code, VERIFIER, REDIRECT), app_codes.Grant)

    def test_a_wrong_verifier_is_refused_and_burns_the_code(self):
        code = self.issue()
        for wrong in ('w' * 43, 'v' * 44, '', 'é' * 43, 'v' * 200):
            self.assertIsInstance(self.codes.redeem(code, wrong, REDIRECT), app_codes.Refusal,
                                  repr(wrong))
        # the right verifier arrives too late: the first failed try used the code up
        self.assertIsInstance(self.codes.redeem(code, VERIFIER, REDIRECT), app_codes.Refusal)

    def test_a_wrong_verifier_burns_the_code_at_the_first_try(self):
        code = self.issue()
        self.assertIsInstance(self.codes.redeem(code, 'w' * 43, REDIRECT), app_codes.Refusal)
        self.assertIsInstance(self.codes.redeem(code, VERIFIER, REDIRECT), app_codes.Refusal)

    def test_a_redirect_uri_that_differs_in_any_way_is_refused(self):
        for other in ('http://127.0.0.1:49153/callback', 'http://127.0.0.1:49152/callback/',
                      'http://127.0.0.1:49152/Callback', 'http://127.0.0.1:49152/callback?x=1',
                      'https://127.0.0.1:49152/callback', 'http://localhost:49152/callback',
                      'http://127.0.0.1:49152/callback ', ''):
            with self.subTest(redirect_uri=other):
                code = self.issue()
                self.assertIsInstance(self.codes.redeem(code, VERIFIER, other), app_codes.Refusal)

    def test_an_unknown_or_malformed_code_is_refused(self):
        for code in ('', 'nope', 'x' * 43, None, 5, 'é' * 43, 'a' * 10000):
            with self.subTest(code=code):
                self.assertIsInstance(self.codes.redeem(code, VERIFIER, REDIRECT),
                                      app_codes.Refusal)

    def test_every_refusal_has_the_same_fixed_word(self):
        code = self.issue()
        refusals = [self.codes.redeem('nope', VERIFIER, REDIRECT),
                    self.codes.redeem(code, 'w' * 43, REDIRECT),
                    self.codes.redeem(code, VERIFIER, REDIRECT)]
        self.assertEqual({r.error for r in refusals}, {'invalid_grant'})

    def test_a_refusal_carries_a_reason_for_the_log_that_never_reaches_the_client_word(self):
        # `reason` is for the service's own log line and audit; `error` is all a client is told
        def reason(code, verifier=VERIFIER, redirect=REDIRECT):
            refusal = self.codes.redeem(code, verifier, redirect)
            self.assertEqual(refusal.error, 'invalid_grant')
            return refusal.reason
        self.assertEqual(reason('nope'), 'unknown')
        self.assertEqual(reason(None), 'malformed')
        self.assertEqual(reason(self.issue(), verifier='w' * 43), 'pkce_mismatch')
        self.assertEqual(reason(self.issue(), verifier='short'), 'pkce_mismatch')
        self.assertEqual(reason(self.issue(), redirect='http://127.0.0.1:1/callback'),
                         'redirect_mismatch')
        used = self.issue()
        self.codes.redeem(used, VERIFIER, REDIRECT)
        self.assertEqual(reason(used), 'reused')
        late = self.issue()
        self.clock.now += 61
        self.assertEqual(reason(late), 'expired')

    def test_two_threads_redeeming_one_code_get_exactly_one_grant(self):
        for _ in range(10):
            code = self.issue()
            results, barrier = [], threading.Barrier(4)

            def attempt():
                barrier.wait()
                results.append(self.codes.redeem(code, VERIFIER, REDIRECT))
            threads = [threading.Thread(target=attempt) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(sum(isinstance(r, app_codes.Grant) for r in results), 1)
            self.assertEqual(sum(isinstance(r, app_codes.Refusal) for r in results), 3)

    def test_the_owner_and_the_device_come_from_the_issued_row(self):
        code = self.issue(owner=('gitlab', 'bob'), device='Bob’s laptop')
        grant = self.codes.redeem(code, VERIFIER, REDIRECT)
        self.assertEqual((grant.owner, grant.device_name), (('gitlab', 'bob'), 'Bob’s laptop'))


class PurgeTest(AppCodesCase):
    def test_rows_expired_more_than_a_day_ago_are_deleted_and_newer_ones_kept(self):
        old = self.issue()
        self.clock.now = NOON + 86400 + 60                 # the first code expired exactly a day ago
        recent = self.issue()
        self.assertEqual(self.codes.purge(), 0)            # "more than" a day: not yet
        self.assertEqual(len(self.rows()), 2)
        self.clock.now += 1
        self.assertEqual(self.codes.purge(), 1)
        self.assertEqual(len(self.rows()), 1)
        self.assertIsInstance(self.codes.redeem(recent, VERIFIER, REDIRECT), app_codes.Grant)
        self.assertIsInstance(self.codes.redeem(old, VERIFIER, REDIRECT), app_codes.Refusal)

    def test_issuing_purges(self):
        self.issue()
        self.clock.now = NOON + 3 * 86400
        self.issue()
        self.assertEqual(len(self.rows()), 1)

    def test_starting_purges(self):
        self.issue()
        self.clock.now = NOON + 3 * 86400
        app_codes.AppCodes(self.db, clock=self.clock)
        self.assertEqual(self.rows(), [])

    def test_a_used_code_is_kept_until_it_is_purged_so_a_replay_is_noticed(self):
        code = self.issue()
        grant = self.codes.redeem(code, VERIFIER, REDIRECT)
        self.codes.attach_key(grant.code_hash, 7)
        self.clock.now = NOON + 3600                       # long expired, not yet purged
        self.assertEqual(self.codes.redeem(code, VERIFIER, REDIRECT).reused_key_id, 7)


if __name__ == '__main__':
    unittest.main()
