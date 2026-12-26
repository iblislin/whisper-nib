# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's pages in zh_TW and English (#39): the gettext catalogue is complete and
current, the language is chosen by the switch's cookie, then Accept-Language, then English, every
page renders in both languages with no English left in the zh_TW one, and nothing a client sends
reaches a page or a redirect. The fixtures are those of tests/test_accounts.py (a fake identity
provider, synthetic accounts).

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_accounts_i18n -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import unittest
from html.parser import HTMLParser
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'tools'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests import test_accounts as base  # noqa: E402

MISSING = base.MISSING
try:
    import babel  # noqa: F401
except ImportError:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = MISSING or 'Babel is missing; install server/requirements-dev.txt'
if not MISSING:
    import update_accounts_translations as catalogue_tool
    from accounts import admins as admins_mod
    from accounts import app as accounts_app
    from accounts import i18n

ZH = {'accept-language': 'zh-TW,zh;q=0.9,en;q=0.8'}
EN = {'accept-language': 'en-US,en;q=0.9'}
LANG_COOKIE = '__Host-wn_lang'
PLACEHOLDER = re.compile(r'\$\w+|\{\w*\}|%\(\w+\)\w|%[sd]')

# What may stay in Latin letters on a zh_TW page: names, units and terms the app's own zh_TW
# keeps, and the test's synthetic data.
KEPT = {'WhisperNib', 'API', 'UTC', 'GPU', 'CPU', 'Token', 'English',
        'entra', 'corp', 'gitlab', 'alice', 'bob', 'laptop', 'phone'}
# cells that hold stored identifiers, never translated (the audit log stays as it is written)
DATA_CELLS = {'動作', '操作者', '對象'}


class Visible(HTMLParser):
    """The words a person reads or hears on a page: text, and the labelling attributes. Code,
    the audit log's identifiers and the chart's dates are data, not wording."""

    def __init__(self, text):
        super().__init__()
        self.found = []
        self.skip = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for name in ('aria-label', 'data-label', 'title', 'alt', 'placeholder'):
            self.found.append(attrs.get(name) or '')
        if tag == 'code' or (tag == 'td' and attrs.get('data-label') in DATA_CELLS):
            self.skip.append(tag)

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()

    def handle_data(self, data):
        if not self.skip:
            self.found.append(data)

    def english(self):
        return sorted({w for text in self.found for w in re.findall(r'[A-Za-z]{2,}', text)}
                      - KEPT)


@unittest.skipIf(MISSING, MISSING)
class CatalogueTest(unittest.TestCase):
    def test_every_string_is_translated_and_the_files_are_current(self):
        self.assertEqual(catalogue_tool.main(['--check']), 0)

    def test_the_check_fails_on_an_untranslated_or_stale_catalogue(self):
        # the control: the check above can fail
        old = catalogue_tool.read_catalogue()
        old.delete('Sign out')
        with mock.patch.object(catalogue_tool, 'read_catalogue', lambda: old):
            self.assertEqual(catalogue_tool.main(['--check']), 1)

    def test_the_extraction_finds_python_and_template_strings(self):
        found = {m if isinstance(m, str) else m[0] for m, _ in catalogue_tool.messages()}
        for msgid in ('Keys', 'Sign-in did not complete', '{days} day', 'Sign out',
                      'Signed in as $identity.', '{day}: {requests} requests, {failed} failed'):
            self.assertIn(msgid, found)

    def test_an_extraction_writes_the_licence_lines_first(self):
        # tests/test_licensing.py wants them as the first two lines: the tool must write them
        # there, or the next update would undo a file fixed by hand
        written = catalogue_tool.po_bytes(catalogue_tool.merged(catalogue_tool.read_catalogue()))
        self.assertEqual(written.decode('utf-8').split('\n')[:2],
                         ['# Copyright 2026 Iblis Lin <iblis@apache.org>',
                          '# SPDX-License-Identifier: Apache-2.0'])

    def test_a_translation_keeps_the_placeholders_of_its_source(self):
        checked = 0
        for message in catalogue_tool.read_catalogue():
            if not message.id:
                continue
            sources = message.id if isinstance(message.id, (list, tuple)) else [message.id]
            strings = message.string if isinstance(message.id, (list, tuple)) else [message.string]
            for string in strings:
                self.assertEqual(sorted(PLACEHOLDER.findall(string)),
                                 sorted(PLACEHOLDER.findall(sources[-1])), message.id)
                checked += bool(PLACEHOLDER.findall(string))
        self.assertGreaterEqual(checked, 15, 'control: the pattern finds placeholders')


@unittest.skipIf(MISSING, MISSING)
class ChoiceTest(unittest.TestCase):
    def test_accept_language(self):
        for header, want in (
                ('zh-TW', 'zh_TW'), ('zh-Hant-TW,en;q=0.5', 'zh_TW'), ('zh', 'zh_TW'),
                ('zh-CN,zh;q=0.9', 'zh_TW'), ('en-GB,zh-TW;q=0.9', 'en'),
                ('en;q=0.2,zh-TW;q=0.8', 'zh_TW'), ('fr,de;q=0.9,zh-TW;q=0.1', 'zh_TW'),
                ('zh-TW;q=0, en', 'en'), ('zh-TW;q=2', None), ('zh-TW;q=abc', None),
                ('fr', None), ('*', None), ('', None), (None, None), (';;;,,,', None),
                ('../../etc/passwd', None), ('zh_TW', None), ('a' * 5000, None),
                ('x,' * 600 + 'zh-TW', None)):       # past ACCEPT_MAX
            with self.subTest(header=str(header)[:40]):
                self.assertEqual(i18n.from_header(header), want)

    def test_the_cookie_wins_over_the_header_and_only_a_listed_value_counts(self):
        self.assertEqual(i18n.choose('zh_TW', 'en'), 'zh_TW')
        self.assertEqual(i18n.choose('en', 'zh-TW'), 'en')
        for junk in ('fr', 'zh-TW', '../zh_TW', '', None, '<script>'):
            self.assertEqual(i18n.choose(junk, 'zh-TW'), 'zh_TW', junk)
            self.assertEqual(i18n.choose(junk, None), 'en', junk)

    def test_numbers_are_grouped(self):
        token = i18n.activate('zh_TW')
        self.addCleanup(i18n.reset, token)
        self.assertEqual((i18n.number(1234567), i18n.number(3600, 1)), ('1,234,567', '3,600.0'))


@unittest.skipIf(MISSING, MISSING)
class PagesCase(base.AccountsCase):
    def pages(self, headers):
        """Every page of the service, by name, as a browser with `headers` gets it."""
        out = {}
        out['landing'] = self.browser().get('/', headers=headers)
        visitor = self.browser()
        out['app sign-in'] = visitor.get('/app/authorize', headers=headers, params=self.ask())
        out['app sign-in again'] = visitor.get('/app/sign-in', headers=headers)
        alice = self.sign_in('entra', 'alice', self.browser())
        admins_mod.Admins(self.db).grant('entra', 'alice')
        bob = self.sign_in('entra', 'bob', self.browser())
        csrf = self.csrf(alice)
        out['new key'] = alice.post('/keys', headers=headers, data={
            'csrf': csrf, 'name': 'laptop', 'end': '30', 'zone': 'Asia/Taipei'})
        out['keys'] = alice.get('/keys', headers=headers)
        out['bad name'] = alice.post('/keys', headers=headers, data={
            'csrf': csrf, 'name': ' ', 'end': '30', 'zone': 'UTC'})
        out['bad expiry'] = alice.post('/keys', headers=headers, data={
            'csrf': csrf, 'name': 'phone', 'end': 'date', 'end_date': '2999-01-01',
            'zone': 'Asia/Taipei'})
        out['admin'] = alice.get('/admin', headers=headers)
        fixed = self.sign_in('entra', 'alice', self.browser(max_key_days=0))
        out['admin, fixed limit'] = fixed.get('/admin', headers=headers)
        out['keys, no limit'] = fixed.get('/keys', headers=headers)
        out['bad policy'] = alice.post('/admin/key-policy', headers=headers, data={
            'csrf': csrf, 'max_days': '0', 'allow_never': 'no'})
        alice.get('/app/authorize', params=self.ask())
        alice.get('/app/authorize', params=self.ask())
        out['consent'] = alice.get('/app/consent', headers=headers)
        out['bad callback'] = self.browser().get('/callback/entra', headers=headers)
        out['forbidden'] = bob.get('/admin', headers=headers)
        out['not found'] = bob.get('/nope', headers=headers)
        out['wrong method'] = bob.put('/keys', headers=headers)
        return out

    def ask(self):
        return {'redirect_uri': 'http://127.0.0.1:49152/callback', 'state': 'S' * 32,
                'code_challenge': 'c' * 43, 'code_challenge_method': 'S256'}

    STATUS = {'bad name': 400, 'bad expiry': 400, 'bad policy': 400, 'bad callback': 400, 'forbidden': 403,
              'not found': 404, 'wrong method': 405}


class RenderTest(PagesCase):
    def test_every_page_renders_in_zh_tw_with_no_english_left(self):
        for name, response in self.pages(ZH).items():
            with self.subTest(page=name):
                self.assertEqual(response.status_code, self.STATUS.get(name, 200))
                self.assertIn('<html lang="zh-Hant-TW">', response.text)
                self.assertEqual(response.headers['content-language'], 'zh-Hant-TW')
                self.assertEqual(response.headers['vary'], 'Accept-Language, Cookie')
                self.assertIn('no-store', response.headers['cache-control'])
                self.assertNotIn('{{', response.text)
                self.assertEqual(Visible(response.text).english(), [])

    def test_every_page_renders_in_english(self):
        for name, response in self.pages(EN).items():
            with self.subTest(page=name):
                self.assertEqual(response.status_code, self.STATUS.get(name, 200))
                self.assertIn('<html lang="en">', response.text)
                self.assertEqual(response.headers['content-language'], 'en')
                self.assertNotIn('{{', response.text)
                # the only Chinese is the switch's own name for the other language
                rest = response.text.replace(i18n.NAMES['zh_TW'], '')
                self.assertEqual(re.findall('[一-鿿]+', rest), [])

    def test_the_english_check_sees_english(self):
        # the control for test_every_page_renders_in_zh_tw_with_no_english_left
        self.assertIn('Sign', Visible(self.browser().get('/', headers=EN).text).english())

    def test_the_zh_tw_wording(self):
        pages = self.pages(ZH)
        self.assertIn('已建立金鑰 laptop', pages['new key'].text)
        self.assertRegex(pages['bad expiry'].text,
                         r'最後一天必須在 \d{4}-\d\d-\d\d 到 \d{4}-\d\d-\d\d 之間。')
        self.assertIn('有效期限是 180 天', pages['consent'].text)
        self.assertIn('這個請求取代了', pages['consent'].text)
        self.assertIn('value="未知裝置"', pages['consent'].text)
        self.assertIn('data-label="時間（UTC）"', pages['admin'].text)

    def test_a_translation_is_escaped_like_the_original(self):
        catalogue = i18n._CATALOGUES['zh_TW']
        with mock.patch.object(catalogue, 'gettext', lambda s: '<b x="1">' + s), \
                mock.patch.dict(accounts_app._templates, {}, clear=True):
            for name, response in self.pages(ZH).items():
                with self.subTest(page=name):
                    self.assertIn('&lt;b x=', response.text)
                    self.assertNotIn('<b x=', response.text)

    def test_stacked_tables_label_every_cell_with_its_column(self):
        pages = self.pages(ZH)
        seen = 0
        for name in ('keys', 'admin'):
            text = pages[name].text
            for table in re.findall(r'<table[^>]*app-stack[^>]*>.*?</table>', text, re.S):
                heads = [h for h in re.findall(r'<th(?:\s[^>]*)?>(.*?)</th>', table) if h]
                body = table.split('<tbody>')[1]
                for row in re.findall(r'<tr>(.*?)</tr>', body, re.S):
                    labels = re.findall(r'<td[^>]* data-label="([^"]*)"', row)
                    self.assertEqual(labels, heads, name)
                    seen += 1
            self.assertEqual(len(re.findall(r'<table', text)),
                             len(re.findall(r'<table[^>]*app-stack', text)), name)
        self.assertGreaterEqual(seen, 8, 'control: rows were checked')


@unittest.skipIf(MISSING, MISSING)
class StackedCssTest(unittest.TestCase):
    def test_the_narrow_screen_rules_show_each_cells_column_name(self):
        # the labels of test_stacked_tables_label_every_cell_with_its_column are seen only
        # because of these rules (screenshots at 360 px: by hand, with a headless browser)
        with open(os.path.join(REPO, 'server', 'accounts', 'static', 'app', 'app.css'),
                  encoding='utf-8') as f:
            css = f.read()
        narrow = css.split('.app-shell { flex-direction', 1)[1]    # inside the phone's @media
        self.assertIn('content: attr(data-label);', narrow)
        self.assertIn('.ui.table.app-stack > thead { display: none; }', narrow)
        # at every width: a status label never breaks, and a table cut at an edge shows it
        wide = css.split('@media (max-width: 767px) { html', 1)[1].split('.app-shell {', 1)[1]
        self.assertIn('.app-pane .ui.label { white-space: nowrap; }', wide)
        self.assertIn('rgba(0, 0, 0, 0.2), rgba(0, 0, 0, 0)) right', wide)


class SwitchTest(PagesCase):
    def test_the_switch_sets_a_cookie_that_the_pages_follow(self):
        client = self.client
        response = client.get('/language/zh_TW?page=home', headers=EN)
        self.assertEqual((response.status_code, response.headers['location']), (303, '/'))
        cookie = response.headers['set-cookie']
        parts = [p.strip().lower() for p in cookie.split(';')]
        self.assertEqual(parts[0], LANG_COOKIE.lower() + '=zh_tw')
        for attribute in ('secure', 'httponly', 'samesite=lax', 'path=/', 'max-age=31536000'):
            self.assertIn(attribute, parts)
        self.assertFalse([p for p in parts if p.startswith('domain')], cookie)
        self.assertIn('lang="zh-Hant-TW"', client.get('/', headers=EN).text)
        client.get('/language/en?page=home', headers=ZH)
        self.assertIn('<html lang="en">', client.get('/', headers=ZH).text)

    def test_the_cookie_is_not_needed_to_sign_in_and_survives_it(self):
        self.client.get('/language/zh_TW')
        self.sign_in()
        self.assertIn('你的 API 金鑰', self.client.get('/keys').text)
        other = self.sign_in('entra', 'bob', self.browser())
        self.assertIsNone(other.cookies.get(LANG_COOKIE))

    def test_the_switch_offers_the_other_language_on_each_page(self):
        pages = self.pages(ZH)
        for name, where in (('landing', 'home'), ('keys', 'keys'), ('bad name', 'keys'),
                            ('admin', 'admin'), ('consent', 'consent'), ('app sign-in', 'app'),
                            ('app sign-in again', 'app'), ('not found', 'home')):
            self.assertEqual(re.findall(r'href="/language/([^"]*)"', pages[name].text),
                             ['en?page=' + where], name)
        # a key is shown once: nothing on that page leads away and back
        self.assertNotIn('/language/', pages['new key'].text)

    def test_the_switch_of_the_app_sign_in_keeps_the_waiting_request(self):
        client = self.browser()
        client.get('/app/authorize', params=self.ask())
        response = client.get('/language/zh_TW?page=app')
        self.assertEqual(response.headers['location'], '/app/sign-in')
        page = client.get('/app/sign-in')
        self.assertEqual(page.status_code, 200)
        self.assertIn('登入以連接 WhisperNib 程式', page.text)
        done = self.callback('entra', 'alice', client)
        self.assertEqual(done.headers['location'], '/app/consent')
        self.assertEqual(client.get('/app/sign-in').headers['location'], '/app/consent')
        self.assertEqual(self.browser().get('/app/sign-in').headers['location'], '/')

    def test_the_switch_never_redirects_anywhere_else(self):
        for query in ('page=https://evil.test/', 'page=//evil.test', 'page=/admin',
                      'page=%2F%2Fevil.test', 'next=https://evil.test', 'page=',
                      'page=keys%0d%0aX-Evil:1', ''):
            with self.subTest(query=query):
                response = self.client.get('/language/en?' + query,
                                           headers={'referer': 'https://evil.test/'})
                self.assertEqual((response.status_code, response.headers['location']), (303, '/'))
        for page, where in accounts_app.SWITCH_PAGES.items():
            response = self.client.get('/language/en?page=' + page)
            self.assertEqual(response.headers['location'], where)

    def test_an_unlisted_language_is_refused_and_never_echoed(self):
        for code in ('fr', 'zh-TW', '%3Cscript%3E', '..%2F..%2Fetc', 'zh_TW%0d%0a'):
            with self.subTest(code=code):
                response = self.client.get('/language/' + code)
                self.assertEqual(response.status_code, 404)
                self.assertNotIn('set-cookie', response.headers)
                self.assertNotIn('<script', response.text)
        response = self.client.get('/', headers={'cookie': LANG_COOKIE + '="><script>x',
                                                 'accept-language': '"><script>y'})
        self.assertIn('<html lang="en">', response.text)
        self.assertNotIn('<script', response.text)

    def test_static_files_do_not_vary(self):
        response = self.client.get('/static/app/app.css', headers=ZH)
        self.assertNotIn('vary', response.headers)
        self.assertNotIn('content-language', response.headers)


if __name__ == '__main__':
    unittest.main()
