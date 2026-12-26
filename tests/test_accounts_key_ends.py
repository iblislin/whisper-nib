# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The end of a key made on the account service's web page (#342, server/accounts/key_ends.py): the
limit is the server's whatever the form says, a day ends in the person's time zone, a key without an
end needs permission, and only an administrator changes the limit, unless the configuration fixes
it. The fixtures are those of tests/test_accounts.py (a fake identity provider, synthetic accounts).

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_accounts_key_ends -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import datetime
import io
import re
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests import test_accounts as base  # noqa: E402

MISSING = base.MISSING
if not MISSING:
    from accounts import admins as admins_mod
    from accounts import app as accounts_app
    from accounts import config, key_ends
    from gateway import keyctl, keys

DAY = 86400
FORM = {'max_days': '30', 'allow_never': 'no'}


def at(text):
    """Epoch seconds of an ISO time with its offset."""
    return int(datetime.datetime.fromisoformat(text).timestamp())


class EndsCase(base.AccountsCase):
    def setUp(self):
        super().setUp()
        self.clock.now = float(at('2027-01-15T12:00:00+00:00'))
        self.alice = self.sign_in('entra', 'alice')

    def on(self, day, zone='UTC', client=None, **form):
        return self.issue(client or self.alice, 'k', end='date', end_date=day, zone=zone, **form)

    def assertRefused(self, response, says=None):
        self.assertEqual(response.status_code, 400)
        self.assertEqual(base.KEY_RE.findall(response.text), [])
        self.assertEqual(self.store.list(), [])
        if says:
            self.assertIn(says, response.text)

    def assertEnds(self, response, when):
        """The key was made and ends at the epoch second `when` (None: it has no end)."""
        self.assertEqual(response.status_code, 200, response.text)
        key = base.KEY_RE.search(response.text).group(0)
        self.assertEqual(self.store.lookup(key).expires, when)

    def ends(self, client):
        """The values the form offers for the end of a key."""
        select = re.search(r'<select id="key-end".*?</select>', client.get('/keys').text,
                           re.S).group(0)
        return re.findall(r'<option value="([^"]*)"', select)

    def admin(self, **settings):
        admins_mod.Admins(self.db).grant('entra', 'root')
        return self.sign_in('entra', 'root', self.browser(**settings))

    def set_policy(self, client, **form):
        return client.post('/admin/key-policy', data={'csrf': self.csrf(client), **FORM, **form})

    def policy(self):
        policy = key_ends.PolicyStore(self.db).get()
        return policy.max_days, policy.allow_never


@unittest.skipIf(MISSING, MISSING)
class LimitTest(EndsCase):
    def test_a_year_is_the_limit_when_nobody_set_one(self):
        # "not set" is None: an app key is capped only by a value the operator wrote (#48)
        self.assertIsNone(config.Settings(_env_file=None, public_url=base.PUBLIC,
                                          key_db=self.db).max_key_days)
        self.assertEqual(self.ends(self.alice), ['30', '90', '365', 'date'])
        page = self.alice.get('/keys').text
        self.assertIn('at most 365 days', page)
        self.assertIn('min="2027-01-15" max="2028-01-15"', page)
        self.assertRefused(self.on('2028-01-16'), 'from 2027-01-15 to 2028-01-15')
        self.assertEnds(self.on('2028-01-15'), at('2028-01-15T23:59:59+00:00'))
        self.assertEnds(self.issue(self.alice, 'y', end='365'), at('2028-01-15T23:59:59+00:00'))

    def test_a_date_sent_by_hand_is_checked_by_the_server(self):
        for day in ('2027-01-14', '1970-01-01', '9999-12-31', '0001-01-01', '0000-00-00',
                    '2027-02-30', '20270201', '2027-W05-1', '2027-2-1', '2027-02-01T00:00', '',
                    'never', '\uff12\uff10\uff12\uff17-02-01', '2027-02-01\n2099-01-01',
                    '<b>x</b>'):
            with self.subTest(day=day):
                response = self.on(day)
                self.assertRefused(response)
                self.assertNotIn('<b>x', response.text)

    def test_only_the_offered_choices_are_taken(self):
        for end in ('', ' ', '0', '-1', '31', '366', '3650', '1e9', 'nan', 'NEVER', 'Date', '030'):
            with self.subTest(end=end):
                self.assertRefused(self.issue(self.alice, 'k', end=end, end_date='2027-02-01'),
                                   'Choose when the key ends.')
        # a page from before the update names its days in another field: no key, above all no
        # endless one
        self.assertRefused(self.alice.post('/keys', data={
            'csrf': self.csrf(self.alice), 'name': 'old', 'expires_days': ''}))

    def test_a_refused_form_comes_back_filled_in_and_escaped(self):
        form = self.issue(self.alice, '"><b>x</b>', end='date', end_date='2099-01-01',
                          zone='Asia/Tokyo').text.split('action="/keys"')[1]
        self.assertIn('value="&quot;&gt;&lt;b&gt;x&lt;/b&gt;"', form)
        self.assertIn('<option value="date" selected>', form)
        self.assertRegex(form, r'name="end_date"[^>]* value="2099-01-01">')
        self.assertIn('<option value="Asia/Tokyo" selected>', form)
        # a browser that judged the hidden date field would block the form without a word
        self.assertTrue(form.startswith(' novalidate>'), form[:40])
        created = self.issue(self.alice, 'k').text                      # a new form is empty
        self.assertRegex(created, r'name="name"[^>]* value="">')

    def test_the_configured_limit(self):
        for days, offered, last in ((1, ['1', 'date'], '2027-01-16'),
                                    (90, ['30', '90', 'date'], '2027-04-15'),
                                    (120, ['30', '90', '120', 'date'], '2027-05-15'),
                                    (9999, ['30', '90', '365', 'date'], '2037-01-12')):
            with self.subTest(days=days):
                client = self.sign_in('entra', 'cap%d' % days, self.browser(max_key_days=days))
                self.assertEqual(self.ends(client), offered)
                after = datetime.date.fromisoformat(last) + datetime.timedelta(days=1)
                self.assertEqual(self.on(after.isoformat(), client=client).status_code, 400)
                self.assertEqual(self.issue(client, 'n', end='never').status_code, 400)
                self.assertEnds(self.on(last, client=client), at(last + 'T23:59:59+00:00'))

    def test_a_negative_limit_is_refused_at_start(self):
        with self.assertRaises(keys.KeyConfigError):
            self.make_app(max_key_days=-1)

    def test_no_zone_gets_a_key_past_the_rest_of_its_last_day(self):
        now = self.clock()
        for hour in range(0, 24, 5):
            self.clock.now = now + hour * 3600
            for zone in key_ends.zones():
                today = key_ends.local(self.clock(), zone).date()
                end = key_ends.last_second(today + datetime.timedelta(days=30), zone)
                self.assertGreater(end - self.clock(), 30 * DAY - 3 * 3600, zone)
                self.assertLess(end - self.clock(), 31 * DAY + 3 * 3600, zone)


@unittest.skipIf(MISSING, MISSING)
class NoEndTest(EndsCase):
    def test_without_permission_no_way_leads_to_a_key_without_an_end(self):
        self.assertRefused(self.issue(self.alice, 'k', end='never'),
                           'This server does not allow keys without an end.')
        self.assertRefused(self.on(''))                                 # the empty date
        self.assertRefused(self.issue(self.alice, 'k', end=''))
        self.assertRefused(self.alice.post('/keys', data={'csrf': self.csrf(self.alice),
                                                          'name': 'k'}))
        self.assertNotIn('never', self.ends(self.alice))

    def test_zero_in_the_configuration_allows_it_and_an_empty_field_still_does_not_ask_for_it(self):
        client = self.sign_in('entra', 'free', self.browser(max_key_days=0))
        self.assertEqual(self.ends(client), ['30', '90', '365', 'date', 'never'])
        self.assertRefused(self.on('', client=client))
        self.assertRefused(self.issue(client, 'k', end=''))
        response = self.issue(client, 'k', end='never')
        self.assertEnds(response, None)
        self.assertIn('It has no end.', response.text)
        self.assertIn('data-label="Expires">Never</td>', response.text)
        self.assertEnds(self.on('2037-01-12', client=client), at('2037-01-12T23:59:59+00:00'))
        self.assertEqual(self.on('2037-01-13', client=client).status_code, 400)


@unittest.skipIf(MISSING, MISSING)
class DayTest(EndsCase):
    def test_a_day_ends_in_the_persons_zone(self):
        for zone, end in (('UTC', '2027-02-01T23:59:59+00:00'),
                          ('Asia/Taipei', '2027-02-01T23:59:59+08:00'),
                          ('America/New_York', '2027-02-01T23:59:59-05:00'),
                          ('Asia/Kathmandu', '2027-02-01T23:59:59+05:45')):
            with self.subTest(zone=zone):
                self.assertEnds(self.on('2027-02-01', zone), at(end))

    def test_a_change_to_summer_time_before_and_on_the_last_day(self):
        # New York goes to summer time on 2027-03-14 and back on 2027-11-07
        for day, end in (('2027-03-13', '2027-03-13T23:59:59-05:00'),
                         ('2027-03-14', '2027-03-14T23:59:59-04:00'),
                         ('2027-11-06', '2027-11-06T23:59:59-04:00'),
                         ('2027-11-07', '2027-11-07T23:59:59-05:00')):
            with self.subTest(day=day):
                self.assertEnds(self.on(day, 'America/New_York'), at(end))
        def length(day):
            before = day - datetime.timedelta(days=1)
            return key_ends.last_second(day, 'America/New_York') \
                - key_ends.last_second(before, 'America/New_York')
        self.assertEqual(length(datetime.date(2027, 3, 14)), 23 * 3600)
        self.assertEqual(length(datetime.date(2027, 11, 7)), 25 * 3600)

    def test_a_day_that_begins_where_the_clock_jumps_at_midnight(self):
        # Beirut springs from 00:00 to 01:00 on 2027-03-28: the 27th ends where the 28th begins
        self.assertEqual(key_ends.last_second(datetime.date(2027, 3, 27), 'Asia/Beirut') + 1,
                         at('2027-03-28T01:00:00+03:00'))

    def test_today_is_the_zones_today(self):
        self.clock.now = float(at('2027-01-15T17:00:00+00:00'))     # the 16th in Taipei
        self.assertRefused(self.on('2027-01-15', 'Asia/Taipei'), 'from 2027-01-16')
        self.assertEnds(self.on('2027-01-15', 'UTC'), at('2027-01-15T23:59:59+00:00'))
        self.assertEnds(self.issue(self.alice, 'q', end='30', zone='Asia/Taipei'),
                        at('2027-02-15T23:59:59+08:00'))

    def test_the_last_second_of_today_makes_no_key_and_no_error_page(self):
        client = self.sign_in('entra', 'late', self.browser())
        self.clock.now = float(at('2027-01-15T19:59:59+00:00'))
        self.assertRefused(self.on('2027-01-15', 'Asia/Dubai', client), 'from 2027-01-16')

    def test_a_day_that_ends_between_the_check_and_the_write(self):
        real = keys.KeyStore.issue

        def late(store, *args, **kw):           # parse_end() passed a second ago
            self.clock.now = float(at('2027-01-15T23:59:59+00:00')) + 0.2
            return real(store, *args, **kw)
        self.clock.now = float(at('2027-01-15T23:59:58+00:00'))
        client = self.sign_in('entra', 'late', self.browser())
        csrf = self.csrf(client)
        with mock.patch.object(keys.KeyStore, 'issue', late):
            self.assertRefused(client.post('/keys', data={
                'csrf': csrf, 'name': 'k', 'end': 'date', 'end_date': '2027-01-15',
                'zone': 'UTC'}), 'from 2027-01-16')

    def test_a_day_that_ends_just_after_the_write(self):
        real = keys.KeyStore.issue

        def slow(store, *args, **kw):
            key = real(store, *args, **kw)
            self.clock.now = float(at('2027-01-15T23:59:59+00:00')) + 0.2
            return key
        self.clock.now = float(at('2027-01-15T23:59:58+00:00'))
        client = self.sign_in('entra', 'late', self.browser())
        csrf = self.csrf(client)
        with mock.patch.object(keys.KeyStore, 'issue', slow):
            response = client.post('/keys', data={
                'csrf': csrf, 'name': 'k', 'end': 'date', 'end_date': '2027-01-15',
                'zone': 'UTC'})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn('from 2027-01-16', response.text)
        self.assertEqual(base.KEY_RE.findall(response.text), [])

    def test_a_zone_that_is_not_on_the_list_is_refused(self):
        for zone in ('', 'Mars/Base', '../../etc/passwd', '/etc/localtime', 'localtime', 'EST5EDT',
                     'asia/taipei', 'Asia/Taipei\x00', '"><b>x</b>', 'Etc/GMT+12'):
            with self.subTest(zone=zone):
                response = self.issue(self.alice, 'k', zone=zone)
                self.assertRefused(response, 'Choose a time zone from the list.')
                self.assertNotIn('<b>x', response.text)

    def test_the_list_shows_dates_in_the_remembered_zone(self):
        made = self.issue(self.alice, 'k', end='date', end_date='2027-02-01', zone='Asia/Tokyo')
        self.assertIn('Its last day is 2027-02-01.', made.text)
        cookie = made.headers['set-cookie'].lower()
        for part in ('__host-wn_zone=', 'secure', 'httponly', 'samesite=lax', 'path=/'):
            self.assertIn(part, cookie)
        page = self.alice.get('/keys').text
        self.assertIn('data-label="Expires">2027-02-01</td>', page)
        self.assertIn('data-label="Created">2027-01-15 21:00</td>', page)
        self.assertIn('Time zone of this list: UTC+09:00 Tokyo.', page)
        self.assertIn('<option value="Asia/Tokyo" selected>', page)

    def test_the_zone_a_page_starts_with(self):
        def selected(language, cookie=None):
            client = self.sign_in('entra', 'alice', self.browser())
            if cookie:
                client.cookies.set(accounts_app.ZONE_COOKIE, cookie,
                                   domain='accounts.example.test', path='/')
            page = client.get('/keys', headers={'accept-language': language}).text
            self.assertNotIn('<b>x', page)
            return re.findall(r'<option value="([^"]*)" selected>',
                              page.split('id="key-zone"')[1])
        self.assertEqual(selected('zh-TW'), ['Asia/Taipei'])
        self.assertEqual(selected('en'), ['UTC'])
        self.assertEqual(selected('en', 'Asia/Tokyo'), ['Asia/Tokyo'])
        for junk in ('Mars/Base', '../../etc/passwd', '><b>x'):
            self.assertEqual(selected('en', junk), ['UTC'], junk)

    def test_the_list_of_zones(self):
        self.assertGreater(len(key_ends.zones()), 300, 'control: the system has zone data')
        self.assertLessEqual({'UTC', 'Asia/Taipei', 'America/New_York', 'Europe/London'},
                             key_ends.zones())
        with mock.patch('zoneinfo.available_timezones', return_value=set()):
            key_ends.zones.cache_clear()
            try:                            # no zone data at all: UTC is left
                self.assertEqual(key_ends.zones(), {'UTC'})
                self.assertEqual(key_ends.zone_or_default('Asia/Taipei'), 'UTC')
            finally:
                key_ends.zones.cache_clear()


@unittest.skipIf(MISSING, MISSING)
class FarEndTest(EndsCase):
    """A key made on the command line may name any number of days; a date stops after 9999."""

    def keyctl(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = keyctl.main(['--db', self.db, *args])
        return status, out.getvalue(), err.getvalue()

    def test_keyctl_refuses_an_end_after_the_year_9999(self):
        for days in ('3000000', '1e12', '1e308', 'inf', 'nan'):
            with self.subTest(days=days):
                status, out, err = self.keyctl('issue', '--owner', 'entra:alice', '--name', 'k',
                                               '--expires-days', days)
                self.assertEqual((status, out), (2, ''))
                self.assertIn('9999', err)
        self.assertEqual(self.store.list(), [])
        status, out, _err = self.keyctl('issue', '--owner', 'entra:alice', '--name', 'k',
                                        '--expires-days', '2000000')       # the control
        self.assertEqual(status, 0)

    def test_a_key_that_an_older_keyctl_made_does_not_break_the_pages(self):
        for name, expires in (('far', at('9999-12-31T23:00:00+00:00')), ('farther', 10 ** 15)):
            self.issue(self.alice, name)
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute('UPDATE keys SET expires = ? WHERE name = ?', (expires, name))
        page = self.alice.get('/keys')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.text.count('data-label="Expires">After the year 9999</td>'), 2)
        self.assertNotIn('/calendar', page.text)
        for record in self.store.list():
            self.assertEqual(self.alice.get('/keys/%d/calendar' % record.id).status_code, 404)
        status, out, _err = self.keyctl('list')
        self.assertEqual(status, 0)
        self.assertEqual(out.count('after 9999'), 2)

    def test_the_latest_end_there_is_shows_its_day_in_every_zone(self):
        self.issue(self.alice, 'k')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE keys SET expires = ?', (keys.MAX_EXPIRES,))
        for zone in ('Pacific/Kiritimati', 'Pacific/Pago_Pago'):
            client = self.sign_in('entra', 'alice', self.browser())
            client.cookies.set(accounts_app.ZONE_COOKIE, zone,
                               domain='accounts.example.test', path='/')
            self.assertIn('data-label="Expires">9999-12-', client.get('/keys').text, zone)
            record = self.store.list()[0]
            self.assertEqual(client.get('/keys/%d/calendar' % record.id).status_code, 200, zone)


@unittest.skipIf(MISSING, MISSING)
class AdminPolicyTest(EndsCase):
    def test_an_administrator_changes_the_limit_and_it_counts_at_once(self):
        root = self.admin()
        response = self.set_policy(root, max_days='30')
        self.assertEqual((response.status_code, response.headers['location']), (303, '/admin'))
        self.assertEqual(self.policy(), (30, False))
        self.assertEqual(self.ends(self.alice), ['30', 'date'])
        self.assertRefused(self.on('2027-02-15'))
        self.assertRefused(self.issue(self.alice, 'k', end='90'))
        self.set_policy(root, max_days='730', allow_never='yes')
        self.assertEnds(self.on('2029-01-14'), at('2029-01-14T23:59:59+00:00'))
        self.assertEnds(self.issue(self.alice, 'k', end='never'), None)
        self.assertRegex(root.get('/admin').text, r'name="max_days"[^>]* value="730">')
        rows = [(r.actor, r.target, r.detail) for r in self.audit('limit_changed')]
        self.assertEqual(rows, [
            ('entra:root', 'web_keys', {'old': '365 days', 'new': '30 days'}),
            ('entra:root', 'web_keys', {'old': '30 days', 'new': '730 days, or no end'})])

    def test_saving_the_same_again_is_no_change_in_the_audit_log(self):
        root = self.admin()
        self.set_policy(root, max_days='365')
        self.assertEqual(self.audit('limit_changed'), [])

    def test_a_change_leaves_the_keys_that_exist_as_they_are(self):
        root = self.admin()
        self.set_policy(root, max_days='365', allow_never='yes')
        self.issue(self.alice, 'year', end='365')
        self.issue(self.alice, 'endless', end='never')
        before = [(r.id, r.expires, r.status(self.clock())) for r in self.store.list()]
        self.set_policy(root, max_days='1', allow_never='no')
        self.assertEqual([(r.id, r.expires, r.status(self.clock())) for r in self.store.list()],
                         before)
        self.assertEqual([b[2] for b in before], ['active', 'active'])
        self.assertIn('Keys that exist already keep their end.', root.get('/admin').text)

    def test_nobody_else_changes_it(self):
        self.assertEqual(self.set_policy(self.alice).status_code, 403)
        self.assertEqual(self.browser().post('/admin/key-policy', data=FORM).status_code, 303)
        self.assertEqual(self.policy(), (365, False))

    def test_it_needs_the_csrf_token(self):
        root = self.admin()
        for csrf in ('', 'nope', self.csrf(self.alice)):
            self.assertEqual(self.set_policy(root, csrf=csrf).status_code, 403)
        self.assertEqual(self.policy(), (365, False))
        self.assertEqual(self.set_policy(root).status_code, 303)        # the control

    def test_somebody_who_is_no_administrator_any_more_is_refused(self):
        root = self.admin()
        csrf = self.csrf(root)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DELETE FROM account_admins')
        self.assertEqual(self.set_policy(root, csrf=csrf).status_code, 403)
        self.assertEqual(self.policy(), (365, False))

    def test_the_role_that_ends_while_the_request_runs(self):
        root = self.admin()
        csrf = self.csrf(root)
        real = key_ends.PolicyStore.set

        def removed_first(store, *args, **kw):  # after need_admin(), before the write
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute('DELETE FROM account_admins')
            return real(store, *args, **kw)
        with mock.patch.object(key_ends.PolicyStore, 'set', removed_first):
            self.assertEqual(self.set_policy(root, csrf=csrf).status_code, 403)
        self.assertEqual(self.policy(), (365, False))
        self.assertEqual(self.audit('limit_changed'), [])

    def test_a_rule_that_changes_while_a_key_is_asked_for(self):
        root = self.admin()
        real = keys.KeyStore.issue
        for before, after, form, says in (
                ({'max_days': '365'}, {'max_days': '30'}, {'end': '90'},
                 'Choose when the key ends.'),
                ({'max_days': '365'}, {'max_days': '30'},
                 {'end': 'date', 'end_date': '2027-03-01'}, 'from 2027-01-15 to 2027-02-14'),
                ({'allow_never': 'yes'}, {'allow_never': 'no'}, {'end': 'never'},
                 'This server does not allow keys without an end.')):
            with self.subTest(form=form):
                self.set_policy(root, **before)

                def changed_first(store, *args, **kw):      # after parse_end(), before the write
                    self.assertEqual(self.set_policy(root, **after).status_code, 303)
                    return real(store, *args, **kw)
                csrf = self.csrf(self.alice)
                with mock.patch.object(keys.KeyStore, 'issue', changed_first):
                    response = self.alice.post('/keys', data={'csrf': csrf, 'name': 'k',
                                                              'zone': 'UTC', **form})
                self.assertRefused(response, says)

    def end_access(self, suspend=False):
        """What the re-check (#29) writes when it ends somebody's sessions, or suspends them."""
        column, value = ('valid_until', int(self.clock()) - 1) if suspend else ('generation', 1)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO owner_access (provider, subject, %s) VALUES (?, ?, ?)' % column,
                       ('entra', 'root', value))

    def lose(self, how):
        if how == 'role':
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute('DELETE FROM account_admins')
        else:
            self.end_access(suspend=how == 'suspended')

    def restore(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM owner_access WHERE subject = 'root'")

    def test_an_administrators_access_that_ends_while_a_change_runs(self):
        real_set, real_revoke = key_ends.PolicyStore.set, keys.KeyStore.revoke
        self.issue(self.alice, 'hers')
        key_id = self.store.list()[0].id
        for how in ('role', 'sessions ended', 'suspended'):
            for path, real, patched, data in (
                    ('/admin/key-policy', real_set, (key_ends.PolicyStore, 'set'), FORM),
                    ('/admin/keys/%d/revoke' % key_id, real_revoke, (keys.KeyStore, 'revoke'), {})):
                with self.subTest(how=how, path=path):
                    self.restore()
                    root = self.admin()
                    csrf = self.csrf(root)

                    def lost_first(store, *args, **kw):     # after need_admin(), before the write
                        self.lose(how)
                        return real(store, *args, **kw)
                    with mock.patch.object(*patched, lost_first):
                        response = root.post(path, data={'csrf': csrf, **data})
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(self.policy(), (365, False))
                    self.assertIsNone(self.store.get(key_id).revoked)
        self.assertEqual(self.audit('limit_changed') + self.audit('key_revoked'), [])
        self.restore()                                      # the control: with access, both work
        root = self.admin()
        self.assertEqual(self.set_policy(root).status_code, 303)
        self.assertEqual(root.post('/admin/keys/%d/revoke' % key_id,
                                   data={'csrf': self.csrf(root)}).status_code, 303)
        self.assertIsNotNone(self.store.get(key_id).revoked)

    def test_bad_values_change_nothing(self):
        root = self.admin()
        for form in ({'max_days': ''}, {'max_days': '0'}, {'max_days': '-5'}, {'max_days': '3651'},
                     {'max_days': '1.5'}, {'max_days': 'all'}, {'max_days': '\u0663\u0660'},
                     {'max_days': '9' * 5000}, {'allow_never': ''}, {'allow_never': 'true'}):
            with self.subTest(form=str(form)[:40]):
                response = self.set_policy(root, **form)
                self.assertEqual(response.status_code, 400)
                self.assertIn('ui negative message', response.text)
        self.assertEqual(self.policy(), (365, False))

    def test_a_number_of_days_with_a_control_character(self):
        root = self.admin()
        for days in ('30\x1c', '\x1d30', '30\x1f', '\x8530'):        # strip() takes them off
            with self.subTest(days=ascii(days)):
                response = self.set_policy(root, max_days=days)
                self.assertEqual(response.status_code, 400)
                self.assertIn('ui negative message', response.text)
        self.assertEqual(self.policy(), (365, False))

    def test_the_configuration_stands_above_the_page(self):
        self.set_policy(self.admin(), max_days='730', allow_never='yes')
        for days, shown, never in ((90, '90', 'no'), (0, '3650', 'yes')):
            with self.subTest(days=days):
                root = self.admin(max_key_days=days)
                page = root.get('/admin').text
                form = page.split('action="/admin/key-policy"')[1].split('</form>')[0]
                self.assertIn('<code>MAX_KEY_DAYS</code>', page)
                self.assertRegex(form, r'name="max_days"[^>]* value="%s" disabled>' % shown)
                self.assertRegex(form, r'<select [^>]* disabled>')
                self.assertIn('<option value="%s" selected>' % never, form)
                self.assertNotIn('<button', form)
                self.assertEqual(self.set_policy(root).status_code, 403)
        self.assertEqual(self.policy(), (730, True))
        client = self.sign_in('entra', 'capped', self.browser(max_key_days=90))
        self.assertRefused(self.issue(client, 'k', end='never'))
        self.assertRefused(self.issue(client, 'k', end='365'))

    def test_the_page_does_not_change_the_lifetime_of_app_keys(self):
        self.set_policy(self.admin(), max_days='30')
        self.assertEqual(config.app_key_lifetime_days(self.settings()), 180)
        self.assertIn('gets by signing in lasts 180 days.', self.admin().get('/admin').text)

    def test_a_database_from_before_gets_the_table_and_keeps_its_keys(self):
        self.issue(self.alice, 'old')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('DROP TABLE account_key_policy')
        client = self.sign_in('entra', 'alice', self.browser())
        self.assertEqual(self.ends(client), ['30', '90', '365', 'date'])
        self.assertEqual([r.name for r in self.store.list()], ['old'])
        keys.KeyStore(self.db, create=False)            # the gateway opens it as before


if __name__ == '__main__':
    unittest.main()
