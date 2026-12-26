# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The end of a key as a calendar file (#342, server/accounts/key_calendar.py): what the file says and
never says, the rules of RFC 5545 that a name typed by a person could break, and who may load it. The
file is read back here by a small reader written from the RFC, not with the writer's own functions;
the lock of the tests carries no iCalendar library.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_accounts_key_calendar -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import html
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests import test_accounts as base  # noqa: E402

MISSING = base.MISSING
if not MISSING:
    from accounts import admins as admins_mod
    from accounts import app as accounts_app
    from accounts import key_calendar

ALICE = ('entra', 'alice')


def read_ics(data):
    """[{property: value}] of the VEVENTs, each with 'alarms': [{...}]. Strict about the form."""
    assert data.endswith(b'\r\n') and b'\n' not in data.replace(b'\r\n', b''), 'CRLF only'
    assert b'\r' not in data.replace(b'\r\n', b''), 'CRLF only'
    for raw in data.split(b'\r\n'):
        assert len(raw) <= 75, 'a line of %d octets' % len(raw)
        raw.decode('utf-8')                         # no character is cut in two
    lines = data.replace(b'\r\n ', b'').decode('utf-8').split('\r\n')[:-1]
    assert (lines[0], lines[-1]) == ('BEGIN:VCALENDAR', 'END:VCALENDAR')
    events, stack = [], []
    for line in lines:
        assert not re.search(r'[\x00-\x08\x0a-\x1f\x7f]', line), 'a control character'
        name, value = line.split(':', 1)
        if name == 'BEGIN':
            stack.append(value)
            if value == 'VEVENT':
                events.append({'alarms': []})
            elif value == 'VALARM':
                events[-1]['alarms'].append({})
        elif name == 'END':
            assert stack.pop() == value
        elif stack == ['VCALENDAR', 'VEVENT']:
            assert name not in events[-1], name + ' twice'
            events[-1][name] = value
        elif stack == ['VCALENDAR', 'VEVENT', 'VALARM']:
            events[-1]['alarms'][-1][name] = value
    assert stack == []
    return events


def text(value):
    """A TEXT value unescaped; an escape that the RFC does not know is an error."""
    assert not re.search(r'(?<!\\)(?:\\\\)*[,;]', value), 'a bare comma or semicolon'
    return re.sub(r'\\(.)', lambda m: {'n': '\n', 'N': '\n', '\\': '\\', ',': ',',
                                       ';': ';'}[m.group(1)], value)


@unittest.skipIf(MISSING, MISSING)
class CalendarCase(base.AccountsCase):
    def setUp(self):
        super().setUp()
        self.clock.now = datetime.datetime(2027, 1, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
        self.alice = self.sign_in('entra', 'alice')

    def make(self, name='laptop', client=None, **form):
        response = self.issue(client or self.alice, name, **form)
        self.assertEqual(response.status_code, 200)
        return max(r.id for r in self.store.list()), response

    def load(self, key_id, client=None, **kw):
        return (client or self.alice).get('/keys/%d/calendar' % key_id, **kw)

    def events(self, key_id, **kw):
        response = self.load(key_id, **kw)
        self.assertEqual(response.status_code, 200)
        return read_ics(response.content)


class FileTest(CalendarCase):
    def test_three_all_day_events_with_one_alarm_each(self):
        key_id, _ = self.make(end='date', end_date='2027-06-30', zone='Asia/Taipei')
        events = self.events(key_id)
        self.assertEqual([(e['DTSTART;VALUE=DATE'], e['DTEND;VALUE=DATE']) for e in events],
                         [('20270531', '20270601'), ('20270616', '20270617'),
                          ('20270630', '20270701')])
        self.assertEqual([text(e['SUMMARY']) for e in events],
                         ['Renew the WhisperNib key "laptop": it ends on 2027-06-30'] * 2
                         + ['Last day of the WhisperNib key "laptop"'])
        for event in events:
            # one alarm (Outlook takes no second), before the start (it ignores the sign)
            self.assertEqual([a['TRIGGER'] for a in event['alarms']], ['-PT15H'])
            self.assertEqual(event['DTSTAMP'], '20270115T120000Z')
            about = text(event['DESCRIPTION'])
            for part in ('until 2027-06-30', '\n' + base.PUBLIC + '/keys\n', 'create a new key',
                         'delete these events'):
                self.assertIn(part, about)

    def test_a_short_life_has_only_the_reminders_that_are_still_ahead(self):
        for days, count in ((0, 1), (1, 1), (14, 1), (15, 2), (30, 2), (31, 3)):
            with self.subTest(days=days):
                day = datetime.date(2027, 1, 15) + datetime.timedelta(days=days)
                events = self.events(self.make(end='date', end_date=day.isoformat())[0])
                self.assertEqual(len(events), count)
                self.assertEqual(events[-1]['DTSTART;VALUE=DATE'], day.strftime('%Y%m%d'))

    def test_a_second_download_has_the_same_events_and_another_key_has_others(self):
        first, second = self.make(end='90')[0], self.make(end='90')[0]
        uids = [e['UID'] for e in self.events(first)]
        self.clock.now += 3600
        self.assertEqual([e['UID'] for e in self.events(first)], uids)
        self.assertEqual(len(set(uids + [e['UID'] for e in self.events(second)])), 6)

    def test_the_file_never_holds_the_key_its_prefix_or_the_person(self):
        key_id, response = self.make(end='90')
        key = base.KEY_RE.search(response.text).group(0)
        data = self.load(key_id).content.replace(b'\r\n ', b'').decode()
        self.assertIn('laptop', data, 'control: the unfolded file is searched')
        for secret in (key, key[3:11], 'wn_', 'alice', 'entra'):
            self.assertNotIn(secret, data)

    def test_the_last_day_is_the_one_of_the_list(self):
        key_id, _ = self.make(end='date', end_date='2027-06-30', zone='America/Los_Angeles')
        self.assertIn('data-label="Expires">2027-06-30<', self.alice.get('/keys').text)
        self.assertEqual(self.events(key_id)[-1]['DTSTART;VALUE=DATE'], '20270630')

    def test_the_day_of_the_page_in_a_browser_that_has_not_sent_its_zone(self):
        made = self.issue(self.alice, 'k', end='date', end_date='2027-06-30',
                          zone='America/Los_Angeles')
        self.assertIn('Its last day is 2027-06-30.', made.text)
        link = html.unescape(re.search(r'href="(/keys/\d+/calendar[^"]*)"', made.text).group(1))
        self.alice.cookies.delete(accounts_app.ZONE_COOKIE)          # not stored, or not sent
        event = read_ics(self.alice.get(link).content)[-1]
        self.assertEqual(event['DTSTART;VALUE=DATE'], '20270630')
        self.assertIn('until 2027-06-30 (UTC-07:00 Los Angeles).', text(event['DESCRIPTION']))

    def test_an_address_without_a_usable_zone_counts_as_the_page_does_and_says_so(self):
        key_id, _ = self.make(end='date', end_date='2027-06-30', zone='America/Los_Angeles')
        self.alice.cookies.delete(accounts_app.ZONE_COOKIE)
        for query, language, day, said in (
                ('', 'en', '2027-07-01', 'UTC'),                    # the page's default
                ('?zone=Mars%2FBase', 'en', '2027-07-01', 'UTC'),
                ('', 'zh-TW', '2027-07-01', 'UTC+08:00 台北')):
            with self.subTest(query=query, language=language):
                headers = {'accept-language': language}
                page = self.alice.get('/keys', headers=headers).text
                self.assertIn('data-label="%s">%s<' % (
                    'Expires' if language == 'en' else '到期時間', day), page)
                answer = self.alice.get('/keys/%d/calendar%s' % (key_id, query), headers=headers)
                event = read_ics(answer.content)[-1]
                self.assertEqual(event['DTSTART;VALUE=DATE'], day.replace('-', ''))
                self.assertIn(said, text(event['DESCRIPTION']))

    def test_the_file_is_in_the_language_of_the_page(self):
        key_id, _ = self.make(end='90')
        events = self.events(key_id, headers={'accept-language': 'zh-TW'})
        self.assertEqual(text(events[0]['SUMMARY']), '請更新 WhisperNib 金鑰「laptop」：2027-04-15 到期')


class HostileNameTest(CalendarCase):
    NAMES = ('a,b;c\\d', 'x\\n', '\\', ';' * 100, '鍵' * 100, '🔑' * 100, 'é' * 99 + 'x',
             'END:VEVENT', 'a:b"c"', "d'e", ' BEGIN:VALARM', '{day}{page}%s$name')

    def test_every_name_comes_back_as_it_was(self):
        for name in self.NAMES:
            with self.subTest(name=name[:12]):
                self.alice = self.sign_in('entra', 'alice', self.browser(max_keys_per_user=99))
                response = self.load(self.make(name, end='90')[0])
                events = read_ics(response.content)
                self.assertEqual(len(events), 3)
                self.assertEqual(text(events[-1]['SUMMARY']),
                                 'Last day of the WhisperNib key "%s"' % name.strip())
                self.assertEqual(response.headers['content-disposition'],
                                 'attachment; filename="whispernib-key-2027-04-15.ics"')

    def test_line_breaks_and_control_characters(self):
        # the page refuses such a name; keyctl, on the server, does not
        name = 'a\r\nEND:VEVENT\nb\rc\x00\x07\x85\u2028d\te'
        self.store.issue(ALICE, name, expires=self.clock() + 90 * 86400)
        events = self.events(self.store.list()[-1].id)
        self.assertEqual(len(events), 3)
        self.assertEqual(text(events[-1]['SUMMARY']),
                         'Last day of the WhisperNib key "a\nEND:VEVENT\nb\nc    d e"')

    def test_lines_are_folded_by_octets(self):
        for width in range(60, 90):
            for char in 'xé鍵🔑':
                folded = key_calendar.fold('A' * width + char * 60)
                parts = folded[:-2].split(b'\r\n')
                self.assertLessEqual(max(map(len, parts)), 75)
                self.assertGreater(min(map(len, parts[:-1])), 71)
                self.assertEqual(b''.join([parts[0]] + [p[1:] for p in parts[1:]]).decode(),
                                 'A' * width + char * 60)


class AccessTest(CalendarCase):
    def test_only_the_owner_gets_the_file(self):
        key_id, _ = self.make(end='90')
        bob = self.other_browser('entra', 'bob')
        admins_mod.Admins(self.db).grant('entra', 'bob')            # not even an administrator
        namesake = self.sign_in('gitlab', 'alice', self.browser())
        for client in (bob, namesake):
            self.assertEqual(self.load(key_id, client).status_code, 404)
        answer = self.load(key_id, self.browser())
        self.assertEqual((answer.status_code, answer.headers['location']), (303, '/'))
        self.assertEqual(self.load(key_id).status_code, 200)        # the control

    def test_ids_that_are_none(self):
        for text_id in ('0', '99', '-1', 'x', '1' * 40, '%31%0d%0aX:1', '\u0661'):
            self.assertEqual(self.alice.get('/keys/%s/calendar' % text_id).status_code, 404, text_id)

    def test_headers(self):
        response = self.load(self.make(end='90')[0])
        self.assertEqual(response.headers['content-type'], 'text/calendar; charset=utf-8')
        for name, value in accounts_app.SECURITY_HEADERS.items():
            self.assertEqual(response.headers[name], value)
        self.assertNotIn('set-cookie', response.headers)

    def test_the_button_is_there_exactly_for_a_key_that_works_and_ends(self):
        self.alice = self.sign_in('entra', 'alice', self.browser(max_key_days=0))
        ends, response = self.make('ends', end='90')
        link = '<a class="ui button" href="/keys/%d/calendar?zone=UTC" download>Add to calendar</a>'
        self.assertIn(link % ends, response.text)                   # beside the new key
        endless, response = self.make('endless', end='never')
        self.assertNotIn('/keys/%d/calendar' % endless, response.text)
        revoked = self.make('revoked', end='90')[0]
        self.store.revoke(revoked)
        self.store.issue(ALICE, 'over', expires=self.clock() + 60)
        self.clock.now += 61
        page = self.alice.get('/keys').text
        self.assertEqual(re.findall(r'href="/keys/(\d+)/calendar\?zone=UTC"', page), [str(ends)])
        for key_id in (endless, revoked, revoked + 1):
            self.assertEqual(self.load(key_id).status_code, 404)
        note = 'delete its events from your calendar yourself'
        self.assertIn(note, page)
        self.store.revoke(ends)
        self.assertNotIn(note, self.alice.get('/keys').text)


if __name__ == '__main__':
    unittest.main()
