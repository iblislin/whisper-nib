# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the app does when the key it holds stops working (#48 A6, key_health.py):

* a 401 from the server is not trusted at once (a gateway restart or a proxy can say 401): one
  FRESH /health probe, and only when the server answers, one authenticated `GET <base>/models`;
  only a second 401 marks the key invalid (persisted), and the tray is told once per invalidation;
* an app key that expires within 7 days (decision 7) is reminded of at most once a day, and one
  that has expired reads as invalid without asking the server;
* the browser is never opened by any of this: signing in again is the user's click.

The server is an httpx.MockTransport, the clock is injected, the notifier records its calls; keys
are sentinels and no message, log line or exception may contain one.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_key_health -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import datetime
import io
import os
import sys
import threading
import unittest
from unittest import mock

import httpx

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

import fake_keyring  # noqa: E402
from app_timer_support import stop_timers  # noqa: E402
from whisperwriter import app_sign_in  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import key_health  # noqa: E402
from whisperwriter import server_version  # noqa: E402

BASE = 'https://whisper.example.com/v1'
ACCOUNTS = {'url': 'https://whisper.example.com', 'app_sign_in': True}
KEY = 'wn_SENTINEL-health-key-0123456789'
UTC = datetime.timezone.utc
NOW = datetime.datetime(2027, 3, 1, 9, 0, tzinfo=UTC)


def iso(when):
    return when.strftime('%Y-%m-%dT%H:%M:%SZ')


class Case(unittest.TestCase):
    def setUp(self):
        fake_keyring.install(self)
        patch = mock.patch.object(app_sign_in, 'metadata_path',
                                  lambda: os.path.join(self.tmp.name, 'api-accounts.json'))
        patch.start()
        self.addCleanup(patch.stop)
        server_version.reset()
        self.addCleanup(server_version.reset)
        key_health.reset()
        self.addCleanup(key_health.reset)
        self.notices = []
        key_health.set_notifier(lambda title, message: self.notices.append((title, message)))
        self.requests = []
        self.models_status = 401
        self.health = {'version': '0.3.0', 'accounts': ACCOUNTS}
        self.health_status = 200

    def handler(self, request):
        self.requests.append(request)
        if request.url.path == '/health':
            if self.health_status != 200:
                return httpx.Response(self.health_status)
            return httpx.Response(200, json=self.health)
        if request.url.path == '/v1/models':
            return httpx.Response(self.models_status, json={'data': []})
        return httpx.Response(404)

    def http(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def signed_in(self, expires=iso(NOW + datetime.timedelta(days=100)), via='app'):
        credentials.store(BASE, KEY)
        app_sign_in.remember(BASE, key_id=42, prefix='wn_SENTINE', expires=expires, via=via,
                             device_name='DESKTOP-01', accounts_url=ACCOUNTS['url'])

    def paths(self):
        return [r.url.path for r in self.requests]


class SignInByTest(Case):
    """#29: the date a transcription's X-WhisperNib-Sign-In-By header carries."""

    def told(self, value, base_url=BASE, now=NOW):
        return key_health.report_sign_in_by(base_url, value, now=now)

    def test_the_tray_is_told_once_a_day_for_a_hand_typed_key_too(self):
        credentials.store(BASE, KEY)
        ends = iso(NOW + datetime.timedelta(days=13, hours=2))
        self.assertTrue(self.told(ends))
        self.assertFalse(self.told(ends))
        self.assertEqual(len(self.notices), 1)
        self.assertIn('14', self.notices[0][1])
        self.assertIn(app_sign_in.local_date(ends), self.notices[0][1])
        self.assertTrue(self.told(ends, now=NOW + datetime.timedelta(days=1)))

    def test_anything_else_in_the_header_is_ignored(self):
        for value in (None, '', 'soon', 7, iso(NOW - datetime.timedelta(minutes=1))):
            with self.subTest(value=value):
                self.assertFalse(self.told(value))
        self.assertFalse(self.told(iso(NOW + datetime.timedelta(days=1)),
                                   base_url='https://api.openai.com/v1'))
        self.assertEqual(self.notices, [])

    def test_a_reminder_that_fails_does_not_fail_the_dictation(self):
        with mock.patch.object(app_sign_in, 'set_reminded', side_effect=OSError):
            self.assertFalse(self.told(iso(NOW + datetime.timedelta(days=1))))

    def test_a_transcription_passes_the_header_on(self):
        from whisperwriter import transcription
        raw = mock.Mock(headers={'x-whispernib-sign-in-by': '2027-01-18T12:00:00Z'})
        client = mock.Mock()
        client.audio.transcriptions.with_raw_response.create.return_value = raw
        with mock.patch.object(key_health, 'report_sign_in_by') as report:
            transcription._timed_api_request(client, {}, BASE)
        report.assert_called_once_with(BASE, '2027-01-18T12:00:00Z')


class ExpiryTest(Case):
    def state(self, days, **kw):
        self.signed_in(iso(NOW + datetime.timedelta(days=days)), **kw)
        return key_health.expiry(BASE, now=NOW)

    def test_a_key_with_plenty_of_time_left_is_not_reminded_of(self):
        self.assertEqual(self.state(100).state, 'none')

    def test_seven_days_before_the_end_it_starts(self):
        found = self.state(7)
        self.assertEqual((found.state, found.days), ('expiring', 7))
        self.assertEqual(self.state(8).state, 'none')

    def test_one_day_and_a_few_hours_left_counts_whole_days_upward(self):
        self.signed_in(iso(NOW + datetime.timedelta(days=1, hours=3)))
        self.assertEqual(key_health.expiry(BASE, now=NOW).days, 2)

    def test_the_end_itself_and_after_it_is_expired(self):
        self.assertEqual(self.state(0).state, 'expired')
        self.assertEqual(self.state(-3).state, 'expired')

    def test_the_date_is_the_local_date_of_the_expiry(self):
        found = self.state(3)
        expected = (NOW + datetime.timedelta(days=3)).astimezone().date().isoformat()
        self.assertEqual(found.date, expected)

    def test_a_hand_typed_key_has_no_known_end(self):
        self.assertEqual(self.state(2, via='manual').state, 'none')

    def test_no_account_no_reminder(self):
        self.assertEqual(key_health.expiry(BASE, now=NOW).state, 'none')

    def test_an_expiry_that_cannot_be_read_is_not_a_reminder(self):
        self.signed_in('soon')
        self.assertEqual(key_health.expiry(BASE, now=NOW).state, 'none')
        self.signed_in('')
        self.assertEqual(key_health.expiry(BASE, now=NOW).state, 'none')

    def test_a_timestamp_without_a_zone_is_taken_as_utc(self):
        self.signed_in('2027-03-03T09:00:00')
        self.assertEqual(key_health.expiry(BASE, now=NOW).days, 2)


class ReminderTest(Case):
    def test_an_expiring_key_notifies_once_a_day(self):
        self.signed_in(iso(NOW + datetime.timedelta(days=4)))
        self.assertTrue(key_health.remind_expiry(BASE, now=NOW))
        self.assertFalse(key_health.remind_expiry(BASE, now=NOW + datetime.timedelta(minutes=30)))
        self.assertEqual(len(self.notices), 1)
        self.assertTrue(key_health.remind_expiry(BASE, now=NOW + datetime.timedelta(days=1)))
        self.assertEqual(len(self.notices), 2)

    def test_the_once_a_day_memory_survives_a_restart(self):
        self.signed_in(iso(NOW + datetime.timedelta(days=4)))
        key_health.remind_expiry(BASE, now=NOW)
        key_health.reset()
        key_health.set_notifier(lambda title, message: self.notices.append((title, message)))
        self.assertFalse(key_health.remind_expiry(BASE, now=NOW + datetime.timedelta(minutes=30)))
        self.assertEqual(len(self.notices), 1)

    def test_the_message_names_the_days_and_the_date_and_where_to_sign_in_again(self):
        self.signed_in(iso(NOW + datetime.timedelta(days=4)))
        key_health.remind_expiry(BASE, now=NOW)
        title, message = self.notices[0]
        self.assertEqual(title, 'WhisperNib')
        self.assertIn('4 天', message)
        self.assertIn((NOW + datetime.timedelta(days=4)).astimezone().date().isoformat(), message)
        self.assertIn('重新登入', message)

    def test_an_expired_key_says_it_is_no_longer_valid(self):
        self.signed_in(iso(NOW - datetime.timedelta(days=1)))
        self.assertTrue(key_health.remind_expiry(BASE, now=NOW))
        self.assertIn('已失效', self.notices[0][1])

    def test_no_reminder_for_a_key_with_time_left_or_a_hand_typed_one(self):
        self.signed_in(iso(NOW + datetime.timedelta(days=40)))
        self.assertFalse(key_health.remind_expiry(BASE, now=NOW))
        self.signed_in(iso(NOW + datetime.timedelta(days=2)), via='manual')
        self.assertFalse(key_health.remind_expiry(BASE, now=NOW))
        self.assertEqual(self.notices, [])

    def test_signing_in_again_ends_the_reminders_of_the_old_key(self):
        self.signed_in(iso(NOW + datetime.timedelta(days=4)))
        key_health.remind_expiry(BASE, now=NOW)
        self.signed_in(iso(NOW + datetime.timedelta(days=180)))
        self.assertFalse(key_health.remind_expiry(BASE, now=NOW + datetime.timedelta(days=2)))

    def test_the_openai_api_and_an_empty_url_are_never_reminded(self):
        self.assertFalse(key_health.remind_expiry('https://api.openai.com/v1', now=NOW))
        self.assertFalse(key_health.remind_expiry('', now=NOW))

    def test_without_a_notifier_it_does_not_fail(self):
        key_health.set_notifier(None)
        self.signed_in(iso(NOW + datetime.timedelta(days=4)))
        key_health.remind_expiry(BASE, now=NOW)


class UnauthorizedTest(Case):
    def check(self):
        return key_health.check_unauthorized(BASE, http=self.http())

    def test_a_fresh_probe_and_an_authenticated_call_mark_the_key_when_both_agree(self):
        self.signed_in()
        self.assertTrue(self.check())
        self.assertEqual(self.paths(), ['/health', '/v1/models'])
        self.assertEqual(self.requests[1].headers['authorization'], f'Bearer {KEY}')
        self.assertNotIn('authorization', {k.lower() for k in self.requests[0].headers})
        self.assertTrue(app_sign_in.is_invalid(BASE))

    def test_the_tray_is_told_once_per_invalidation(self):
        self.signed_in()
        self.check()
        self.check()
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.notices[0][0], 'WhisperNib')
        self.assertIn('重新登入', self.notices[0][1])
        self.assertIn('已失效', self.notices[0][1])

    def test_a_server_that_does_not_answer_proves_nothing(self):
        self.signed_in()
        self.health_status = 503
        self.assertFalse(self.check())
        self.assertEqual(self.paths(), ['/health'])
        self.assertFalse(app_sign_in.is_invalid(BASE))
        self.assertEqual(self.notices, [])

    def test_a_key_the_server_accepts_after_all_is_not_marked(self):
        self.signed_in()
        self.models_status = 200
        self.assertFalse(self.check())
        self.assertFalse(app_sign_in.is_invalid(BASE))
        self.assertEqual(self.notices, [])

    def test_a_models_call_that_fails_in_transit_is_not_a_verdict(self):
        self.signed_in()

        def handler(request):
            if request.url.path == '/health':
                return httpx.Response(200, json=self.health)
            raise httpx.ConnectError('gone', request=request)

        self.assertFalse(key_health.check_unauthorized(
            BASE, http=httpx.Client(transport=httpx.MockTransport(handler))))
        self.assertFalse(app_sign_in.is_invalid(BASE))

    def test_no_stored_key_nothing_to_check(self):
        self.assertFalse(self.check())
        self.assertEqual(self.requests, [])

    def test_the_openai_api_is_not_ours_to_judge(self):
        credentials.store('https://api.openai.com/v1', KEY)
        self.assertFalse(key_health.check_unauthorized('https://api.openai.com/v1', http=self.http()))
        self.assertEqual(self.requests, [])

    def test_the_browser_is_never_opened(self):
        self.signed_in()
        import webbrowser
        with mock.patch.object(webbrowser, 'open', side_effect=AssertionError('browser')), \
                mock.patch('PySide6.QtGui.QDesktopServices.openUrl',
                           side_effect=AssertionError('browser')):
            self.check()
            key_health.remind_expiry(BASE, now=NOW)

    def test_the_key_is_in_no_message_log_or_notice(self):
        self.signed_in(iso(NOW + datetime.timedelta(days=3)))
        captured = io.StringIO()
        with contextlib.redirect_stderr(captured), contextlib.redirect_stdout(captured), \
                self.assertLogs(level='DEBUG') as logs:
            import logging
            logging.getLogger('whisperwriter').debug('probe')
            self.check()
            key_health.remind_expiry(BASE, now=NOW)
        text = captured.getvalue() + '\n'.join(logs.output) + repr(self.notices)
        self.assertNotIn(KEY, text)

    def test_the_marker_goes_when_a_new_key_is_remembered_or_the_account_is_forgotten(self):
        self.signed_in()
        self.check()
        self.assertTrue(app_sign_in.is_invalid(BASE))
        self.signed_in()                       # signing in again
        self.assertFalse(app_sign_in.is_invalid(BASE))
        self.check()
        app_sign_in.forget(BASE)
        self.assertFalse(app_sign_in.is_invalid(BASE))

    def test_clear_invalid_is_for_a_key_typed_in_by_hand(self):
        credentials.store(BASE, KEY)
        app_sign_in.mark_invalid(BASE)
        self.assertTrue(app_sign_in.is_invalid(BASE))
        app_sign_in.clear_invalid(BASE)
        self.assertFalse(app_sign_in.is_invalid(BASE))

    def test_a_marker_for_another_server_is_not_this_ones(self):
        app_sign_in.mark_invalid('https://other.example.org/v1')
        self.assertFalse(app_sign_in.is_invalid(BASE))

    def test_the_marker_survives_a_restart_it_is_in_the_file(self):
        app_sign_in.mark_invalid(BASE)
        with open(app_sign_in.metadata_path(), encoding='utf-8') as handle:
            self.assertIn('invalid', handle.read())


class ReportTest(Case):
    """key_health.report_unauthorized: what transcription calls on a 401, off the caller's thread."""

    def run_report(self, base_url=BASE, source='other'):
        real = key_health.check_unauthorized

        def check(url, http=None):
            return real(url, http=self.http())

        with mock.patch.object(key_health, 'check_unauthorized', check):
            thread = key_health.report_unauthorized(base_url, source)
            if thread is not None:
                thread.join(5)
                self.assertFalse(thread.is_alive())
        return thread

    def test_it_checks_on_a_thread_of_its_own(self):
        self.signed_in()
        thread = self.run_report()
        self.assertIsNotNone(thread)
        self.assertNotEqual(thread.ident, threading.get_ident())
        self.assertTrue(app_sign_in.is_invalid(BASE))

    def test_a_key_from_the_environment_is_not_the_stores_to_mark(self):
        self.signed_in()
        self.assertIsNone(self.run_report(source='env'))
        self.assertFalse(app_sign_in.is_invalid(BASE))

    def test_the_openai_api_is_skipped(self):
        self.assertIsNone(self.run_report(base_url='https://api.openai.com/v1'))

    def test_a_burst_of_401s_is_one_check(self):
        self.signed_in()
        release = threading.Event()
        calls = []

        def check(url, http=None):
            calls.append(url)
            release.wait(5)
            return False

        with mock.patch.object(key_health, 'check_unauthorized', check):
            first = key_health.report_unauthorized(BASE, 'other')
            second = key_health.report_unauthorized(BASE, 'other')
            self.assertIsNotNone(first)
            self.assertIsNone(second)
            release.set()
            first.join(5)
        self.assertEqual(calls, [BASE])

    def test_a_second_401_soon_after_a_check_does_not_check_again(self):
        self.signed_in()
        self.models_status = 200
        self.run_report()
        before = len(self.requests)
        self.assertIsNone(key_health.report_unauthorized(BASE, 'other'))
        self.assertEqual(len(self.requests), before)

    def test_it_checks_again_after_the_interval(self):
        self.signed_in()
        self.models_status = 200
        self.run_report()
        start = key_health._monotonic()
        with mock.patch.object(key_health, '_monotonic',
                               lambda: start + key_health.RECHECK_INTERVAL_S + 1):
            self.assertIsNotNone(self.run_report())

    def test_an_error_in_the_check_never_escapes_the_thread(self):
        self.signed_in()
        with mock.patch.object(key_health, 'check_unauthorized', side_effect=RuntimeError('boom')):
            thread = key_health.report_unauthorized(BASE, 'other')
            thread.join(5)
        self.assertFalse(thread.is_alive())


class TranscriptionHookTest(Case):
    """transcription.transcribe_api reports a 401 and still raises it."""

    def call(self, base_url, error_class='auth', raises=None):
        import numpy as np
        import openai
        from whisperwriter import transcription as tr
        from whisperwriter.utils import ConfigManager

        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['model_options']['api']['base_url'] = base_url
        patch = mock.patch.object(ConfigManager, '_instance', cm)
        patch.start()
        self.addCleanup(patch.stop)
        request = httpx.Request('POST', base_url + '/audio/transcriptions')
        if raises is None:
            raises = openai.AuthenticationError(
                'no', response=httpx.Response(401, request=request), body=None)

        class Client:
            def __init__(self, **kwargs):
                self.audio = mock.Mock()
                self.audio.transcriptions.create.side_effect = raises
                self.audio.transcriptions.with_raw_response.create.side_effect = raises

        with mock.patch.object(tr, 'OpenAI', Client), \
                mock.patch.object(tr.key_health, 'report_unauthorized') as report:
            with self.assertRaises(type(raises)):
                tr.transcribe_api(np.zeros(1600, dtype=np.int16))
        return report

    def test_a_401_from_our_server_is_reported_with_where_the_key_came_from(self):
        credentials.store(BASE, KEY)
        report = self.call(BASE)
        report.assert_called_once_with(BASE, 'other')

    def test_the_environment_source_is_passed_on_for_openai(self):
        # #132: the environment's key is OpenAI's alone (key_health then ignores it: not ours)
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': KEY}):
            report = self.call('https://api.openai.com/v1')
        report.assert_called_once_with('https://api.openai.com/v1', 'env')

    def test_the_environment_key_is_not_sent_to_our_server_so_nothing_is_reported(self):
        # #132: no key was sent, so no key was refused
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': KEY}):
            report = self.call(BASE)
        report.assert_not_called()

    def test_other_errors_are_not_reported(self):
        report = self.call(BASE, raises=RuntimeError('network'))
        report.assert_not_called()


class MainWiringTest(Case):
    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication(sys.argv)
        from whisperwriter import main
        from whisperwriter.utils import ConfigManager
        self.main = main
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.options = cm.config['model_options']
        self.options['api']['base_url'] = BASE
        patch = mock.patch.object(ConfigManager, '_instance', cm)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_reminder_runs_for_an_api_engine(self):
        self.options['use_api'] = True
        with mock.patch.object(key_health, 'remind_expiry') as remind:
            self.main._remind_key_expiry()
        remind.assert_called_once_with(BASE)

    def test_a_local_engine_has_nothing_to_remind_about(self):
        self.options['use_api'] = False
        with mock.patch.object(key_health, 'remind_expiry') as remind:
            self.main._remind_key_expiry()
        remind.assert_not_called()

    def test_an_error_in_the_reminder_does_not_reach_the_start_up(self):
        self.options['use_api'] = True
        with mock.patch.object(key_health, 'remind_expiry', side_effect=RuntimeError('x')):
            self.main._remind_key_expiry()

    def test_the_notice_reaches_the_tray_on_the_gui_thread(self):
        host = self.main.WhisperWriterApp.__new__(self.main.WhisperWriterApp)
        seen = []
        host._on_gui = lambda job: job()
        host.notify = lambda title, message: seen.append((title, message))
        self.addCleanup(stop_timers, host)
        self.main.WhisperWriterApp._connect_key_health(host)
        key_health.notify('a title', 'a message')
        self.assertEqual(seen, [('a title', 'a message')])


class ServerVersionForceTest(unittest.TestCase):
    def setUp(self):
        server_version.reset()
        self.addCleanup(server_version.reset)

    def test_probe_with_force_asks_again_and_replaces_the_cache(self):
        calls = []

        def fetch(url, timeout_s):
            calls.append(url)
            return {'version': '0.3.0', 'n': len(calls)}

        with mock.patch.object(server_version, '_fetch', fetch), \
                mock.patch.object(server_version, 'app_version', lambda: '0.3.0'):
            first = server_version.probe(BASE)
            self.assertEqual(server_version.probe(BASE), first)
            self.assertEqual(len(calls), 1)
            second = server_version.probe(BASE, force=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual(second['n'], 2)
        self.assertEqual(server_version.probe(BASE)['n'], 2)


if __name__ == '__main__':
    unittest.main()
