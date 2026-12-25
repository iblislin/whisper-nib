# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Settings > API, the account block under the API key field (#48, ui/api_account.py): 「登入」 opens
the browser and waits on a worker thread, a signed-in key is described (never shown), 「登出」
asks whether to revoke it on the server, and the block says where the key is stored, that an
environment variable overrides it, that no system keyring exists, why a sign-in is not offered
and why an earlier key could not be moved.

The panel is driven here without a settings window (a base-URL callable stands in for the field);
one test builds the real window and checks the panel is attached to the API key and follows the
Base URL field. The sign-in itself (`app_sign_in`) is patched where a test is about the panel and
real (over httpx.MockTransport) where it is about what the panel stores.

Texts are the zh-TW strings of the design (docs/superpowers/specs/2026-12-11-app-sign-in-design.md,
〈設定 › API 頁的介面草稿〉), which are the translations of the English sources.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_api_account -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import os
import sys
import threading
import time
import unittest
from unittest import mock

import keyring
import keyring.backends.fail

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtWidgets import QApplication, QLabel, QLineEdit  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.buttons import Button  # noqa: E402

import fake_keyring  # noqa: E402
from wait_support import assert_within, wait_for  # noqa: E402
from whisperwriter import app_sign_in  # noqa: E402
from whisperwriter import credentials  # noqa: E402
from whisperwriter import server_version  # noqa: E402
from whisperwriter import sign_in_loopback  # noqa: E402
from whisperwriter.ui import api_account  # noqa: E402

BASE = 'https://whisper.example.com/v1'
ACCOUNTS = {'url': 'https://whisper.example.com', 'app_sign_in': True}
KEY = 'wn_SENTINEL-new-key-0123456789'
EXPIRES = '2027-03-11T12:00:00Z'


def wait_until(condition):
    """True when `condition` came true within wait_support.LIMIT_S. It had a 5 s limit: the
    sign-out and the sign-in run on a worker thread whose result comes back as a queued signal,
    and a loaded machine took longer than that to deliver one (#135)."""
    APP.processEvents()
    return wait_for(condition)


class PanelCase(unittest.TestCase):
    def setUp(self):
        self.fake = fake_keyring.install(self)
        patch = mock.patch.object(app_sign_in, 'metadata_path',
                                  lambda: os.path.join(self.tmp.name, 'api-accounts.json'))
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('OPENAI_API_KEY', None)
        server_version.reset()
        self.addCleanup(server_version.reset)
        # no test of this module may open a connection: a real probe thread would record its
        # failure into the cache of whichever test runs next
        patch = mock.patch.object(server_version, 'prefetch')
        self.prefetch = patch.start()
        self.addCleanup(patch.stop)
        self.base = BASE
        self.advertise(ACCOUNTS)
        self.opened = []
        patch = mock.patch.object(api_account.QDesktopServices, 'openUrl',
                                  lambda url: self.opened.append(url.toString()) or True)
        patch.start()
        self.addCleanup(patch.stop)

    def advertise(self, accounts, base=None):
        health = {'version': '0.3.0'}
        if accounts is not None:
            health.update(capabilities=['accounts'], accounts=accounts)
        server_version.record(base or self.base, health)

    def panel(self):
        made = api_account.ApiAccountPanel(base_url=lambda: self.base)
        self.addCleanup(made.deleteLater)
        made.refresh()
        return made

    def sign_in_stored(self, backend_key=KEY, via='app'):
        credentials.store(self.base, backend_key)
        app_sign_in.remember(self.base, key_id=42, prefix='wn_SENTINE', expires=EXPIRES, via=via,
                             device_name='DESKTOP-01', accounts_url=ACCOUNTS['url'])

    @staticmethod
    def shown(panel, name):
        widget = panel.findChild(Button, name) or panel.findChild(QLabel, name)
        assert widget is not None, name
        return not widget.isHidden()

    def buttons(self, panel):
        return {b.objectName().replace('api_account_', '').replace('_button', ''): not b.isHidden()
                for b in panel.findChildren(Button) if b.objectName().startswith('api_account_')}


class ChoicesTest(PanelCase):
    def test_a_server_that_advertises_accounts_and_has_no_key_offers_sign_in(self):
        panel = self.panel()
        self.assertEqual(panel.state, 'signed_out')
        self.assertEqual(self.buttons(panel), {
            'sign_in': True, 'cancel': False, 'copy_link': False, 'sign_out': False,
            'web': False, 'remove': False})
        self.assertIn('尚未登入', panel.findChild(QLabel, 'api_account_status').text())
        # #237: the pointer to the key field is the sign-in button's tooltip, no line of text
        tip = panel.sign_in_button.toolTip()
        self.assertIn('手動輸入', tip)
        self.assertIn('API key', tip)
        self.assertIsNone(panel.findChild(QLabel, 'api_account_hint'))

    def test_a_server_without_accounts_shows_no_sign_in_only_the_key_field_above(self):
        self.advertise(None)
        panel = self.panel()
        self.assertEqual(panel.state, 'plain')
        self.assertEqual(self.buttons(panel), {k: False for k in (
            'sign_in', 'cancel', 'copy_link', 'sign_out', 'web', 'remove')})
        self.assertTrue(panel.findChild(QLabel, 'api_account_status').isHidden())
        self.assertEqual(panel.sign_in_button.toolTip(), '')

    def test_the_openai_api_and_an_unprobed_server_show_nothing_to_sign_in_to(self):
        self.base = 'https://api.openai.com/v1'
        self.assertEqual(self.panel().state, 'plain')
        self.base = 'https://unprobed.example.com/v1'
        self.assertEqual(self.panel().state, 'plain')

    def test_other_origin_shows_the_same_host_message_and_no_sign_in_button(self):
        self.advertise({'url': 'https://accounts.example.org', 'app_sign_in': True})
        panel = self.panel()
        self.assertEqual(panel.state, 'unavailable')
        self.assertFalse(self.buttons(panel)['sign_in'])
        self.assertIn('不在同一個主機', panel.notice.text())
        self.assertIn('手動輸入', panel.notice.text())
        self.assertFalse(panel.notice.isHidden())

    def test_an_insecure_address_says_so(self):
        base = 'http://10.0.0.5:8000/v1'
        self.base = base
        server_version.record(base, {'version': '0.3.0', 'accounts': {
            'url': 'http://10.0.0.5:8000', 'app_sign_in': True}})
        panel = self.panel()
        self.assertEqual(panel.state, 'unavailable')
        self.assertIn('https', panel.notice.text())

    def test_the_panel_follows_the_base_url_the_form_shows(self):
        panel = self.panel()
        self.assertTrue(self.buttons(panel)['sign_in'])
        self.base = 'https://api.openai.com/v1'
        panel.refresh()
        self.assertFalse(self.buttons(panel)['sign_in'])

    def test_a_probe_that_is_still_running_is_waited_for_not_blocked_on(self):
        self.base = 'https://slow.example.com/v1'
        panel = self.panel()
        self.prefetch.assert_called_with(self.base)
        self.assertEqual(panel.state, 'plain')
        self.advertise(ACCOUNTS, base=self.base)
        server_version.record(self.base, {'version': '0.3.0', 'accounts': {
            'url': 'https://slow.example.com', 'app_sign_in': True}})
        panel.refresh()
        self.assertEqual(panel.state, 'signed_out')


class SigningInTest(PanelCase):
    def click_sign_in(self, panel, finish):
        with mock.patch.object(api_account.app_sign_in, 'finish', finish):
            panel.sign_in_button.click()
        return panel

    def test_clicking_opens_the_browser_and_waits_without_blocking_the_gui(self):
        release = threading.Event()
        started = threading.Event()

        def finish(attempt, http=None):
            started.set()
            release.wait(10)
            raise app_sign_in.SignInFailed('cancelled')

        panel = self.panel()
        before = time.monotonic()
        self.click_sign_in(panel, finish)
        # The click returned without waiting for the worker, which holds for 10 s. An upper bound
        # a stall can only push up: it sits halfway to what a blocking click would take.
        self.assertLess(time.monotonic() - before, 5.0)
        self.addCleanup(release.set)
        self.assertEqual(panel.state, 'waiting')
        self.assertEqual(len(self.opened), 1)
        self.assertTrue(self.opened[0].startswith('https://whisper.example.com/app/authorize?'))
        self.assertTrue(started.wait(20))
        self.assertEqual(self.buttons(panel), {
            'sign_in': False, 'cancel': True, 'copy_link': True, 'sign_out': False,
            'web': False, 'remove': False})
        self.assertIn('whisper.example.com', panel.findChild(QLabel, 'api_account_status').text())
        self.assertIn('登入頁面', panel.findChild(QLabel, 'api_account_status').text())
        panel.cancel_attempt()

    def test_the_gui_thread_keeps_running_events_while_the_sign_in_waits(self):
        release = threading.Event()
        panel = self.panel()
        ticks = []
        from PySide6.QtCore import QTimer
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start()
        self.addCleanup(timer.stop)
        self.click_sign_in(panel, lambda attempt, http=None: release.wait(10) and None)
        self.addCleanup(release.set)
        wait_until(lambda: len(ticks) >= 5)
        self.assertGreaterEqual(len(ticks), 5)
        self.assertEqual(panel.state, 'waiting')
        release.set()
        panel.cancel_attempt()

    def test_success_shows_the_account_and_where_the_key_is_stored_never_the_key(self):
        def finish(attempt, http=None):
            credentials.store(self.base, KEY)
            return app_sign_in.remember(self.base, key_id=42, prefix='wn_SENTINE', expires=EXPIRES,
                                        via='app', device_name='DESKTOP-01',
                                        accounts_url=ACCOUNTS['url'])

        panel = self.panel()
        self.click_sign_in(panel, finish)
        self.assertTrue(wait_until(lambda: panel.state == 'signed_in'))
        status = panel.findChild(QLabel, 'api_account_status').text()
        self.assertIn('已登入', status)
        self.assertIn('wn_SENTINE…', status)
        self.assertIn('DESKTOP-01', status)
        self.assertIn('2027-03-11 到期', status)
        self.assertNotIn(KEY, status)
        self.assertIn('存放在', panel.findChild(QLabel, 'api_account_storage').text())
        self.assertEqual(self.buttons(panel), {
            'sign_in': False, 'cancel': False, 'copy_link': False, 'sign_out': True,
            'web': True, 'remove': False})
        for label in panel.findChildren(QLabel):
            self.assertNotIn(KEY, label.text())

    def test_the_key_is_not_in_any_widget_text_or_tooltip(self):
        self.sign_in_stored()
        panel = self.panel()
        for widget in panel.findChildren(QLabel) + panel.findChildren(Button):
            text = widget.text() if hasattr(widget, 'text') else ''
            self.assertNotIn(KEY, text + widget.toolTip())
        self.assertNotIn(KEY, panel.notice.text())

    def test_a_failed_sign_in_says_the_fixed_sentence_and_offers_to_try_again(self):
        def finish(attempt, http=None):
            raise app_sign_in.SignInFailed('rejected')

        panel = self.panel()
        self.click_sign_in(panel, finish)
        self.assertTrue(wait_until(lambda: panel.state == 'signed_out'))
        self.assertIn('登入沒有完成：伺服器拒絕了這次要求', panel.notice.text())
        self.assertTrue(self.buttons(panel)['sign_in'])

    def test_a_timeout_says_five_minutes(self):
        def finish(attempt, http=None):
            raise app_sign_in.SignInFailed('timeout')

        panel = self.panel()
        self.click_sign_in(panel, finish)
        self.assertTrue(wait_until(lambda: panel.state == 'signed_out'))
        self.assertIn('5 分鐘內沒有收到瀏覽器的回應', panel.notice.text())

    def test_cancel_ends_the_wait_quietly_and_frees_the_port(self):
        panel = self.panel()
        with mock.patch.object(api_account.app_sign_in, 'finish', app_sign_in.finish):
            panel.sign_in_button.click()
        self.assertEqual(panel.state, 'waiting')
        listener = panel.attempt.listener
        panel.cancel_button.click()
        self.assertTrue(wait_until(lambda: panel.state == 'signed_out'))
        self.assertTrue(panel.notice.isHidden())
        import socket
        with socket.socket() as sock:
            self.assertNotEqual(sock.connect_ex(listener.address), 0)

    def test_copy_link_puts_the_attempt_url_on_the_clipboard(self):
        release = threading.Event()
        panel = self.panel()
        self.click_sign_in(panel, lambda attempt, http=None: release.wait(10) and None)
        self.addCleanup(release.set)
        panel.copy_link_button.click()
        self.assertEqual(APP.clipboard().text(), panel.attempt.url)
        panel.cancel_attempt()

    def test_when_the_browser_cannot_be_opened_the_user_is_told_to_copy_the_link(self):
        release = threading.Event()
        panel = self.panel()
        with mock.patch.object(api_account.QDesktopServices, 'openUrl', lambda url: False):
            self.click_sign_in(panel, lambda attempt, http=None: release.wait(10) and None)
        self.addCleanup(release.set)
        self.assertEqual(panel.state, 'waiting')
        self.assertIn('複製登入連結', panel.notice.text())
        panel.cancel_attempt()

    def test_a_server_that_stops_offering_sign_in_between_probe_and_click_is_reported(self):
        panel = self.panel()
        server_version.reset()
        panel.sign_in_button.click()
        self.assertEqual(panel.state, 'plain')
        self.assertEqual(self.opened, [])

    def test_a_second_click_while_waiting_is_not_possible(self):
        release = threading.Event()
        panel = self.panel()
        self.click_sign_in(panel, lambda attempt, http=None: release.wait(10) and None)
        self.addCleanup(release.set)
        self.assertFalse(panel.sign_in_button.isVisibleTo(panel))
        panel.cancel_attempt()

    def test_an_unexpected_error_in_the_worker_is_a_fixed_failure_not_a_traceback(self):
        def finish(attempt, http=None):
            raise RuntimeError('SECRET-DETAIL')

        panel = self.panel()
        self.click_sign_in(panel, finish)
        self.assertTrue(wait_until(lambda: panel.state == 'signed_out'))
        self.assertNotIn('SECRET-DETAIL', panel.notice.text())
        self.assertFalse(panel.notice.isHidden())


class SigningOutTest(PanelCase):
    def run_dialog(self, revoke, accept=True):
        """Patch the sign-out dialog's exec: record the toggle's initial state, then answer."""
        seen = {}

        def exec_(modal):
            seen['revoke_default'] = modal.revoke_toggle.isChecked()
            seen['title'] = modal.windowTitle()
            seen['text'] = modal.text()
            seen['toggle'] = modal.revoke_toggle.text()
            modal.revoke_toggle.setChecked(revoke)
            if accept:
                modal.accept_sign_out()
            return 1 if accept else 0

        patch = mock.patch.object(api_account.SignOutModal, 'exec', exec_)
        patch.start()
        self.addCleanup(patch.stop)
        return seen

    def test_the_dialog_offers_to_revoke_on_the_server_and_it_is_checked_by_default(self):
        self.sign_in_stored()
        seen = self.run_dialog(True)
        panel = self.panel()
        with mock.patch.object(api_account.app_sign_in, 'sign_out',
                               return_value=app_sign_in.SignOut(True, True)) as sign_out:
            panel.sign_out_button.click()
            # the worker thread looks the function up when it runs: not after the patch has gone
            assert_within(self, lambda: sign_out.called, 'the worker to sign out')
        self.assertTrue(seen['revoke_default'])
        self.assertIn('同時在伺服器撤銷這把金鑰（建議）', seen['toggle'])
        self.assertIn('登出', seen['title'])

    def test_confirming_signs_out_with_the_choice_and_shows_the_signed_out_state(self):
        self.sign_in_stored()
        self.run_dialog(False)
        panel = self.panel()
        with mock.patch.object(api_account.app_sign_in, 'sign_out',
                               return_value=app_sign_in.SignOut(False, False)) as sign_out:
            panel.sign_out_button.click()
            assert_within(self, lambda: sign_out.called, 'the worker to sign out')
        sign_out.assert_called_once()
        self.assertEqual(sign_out.call_args.args[0], BASE)
        self.assertIs(sign_out.call_args.kwargs['revoke_on_server'], False)

    def test_cancelling_the_dialog_changes_nothing(self):
        self.sign_in_stored()
        self.run_dialog(True, accept=False)
        panel = self.panel()
        with mock.patch.object(api_account.app_sign_in, 'sign_out') as sign_out:
            panel.sign_out_button.click()
        sign_out.assert_not_called()
        self.assertEqual(panel.state, 'signed_in')

    def test_a_real_sign_out_revokes_and_ends_signed_out(self):
        import httpx
        self.sign_in_stored()
        self.run_dialog(True)
        requests = []

        def handler(request):
            requests.append((request.url.path, request.headers.get('authorization')))
            return httpx.Response(204)

        panel = self.panel()
        with mock.patch.object(api_account.app_sign_in, 'make_client',
                               lambda url=None: httpx.Client(transport=httpx.MockTransport(handler))):
            panel.sign_out_button.click()
            # Signed out is shown as soon as the program has forgotten the key, a moment before the
            # credential store has deleted it: wait for the worker's answer too.
            self.assertTrue(wait_until(lambda: panel.state == 'signed_out' and not panel._busy))
        self.assertEqual(requests,[('/app/revoke', f'Bearer {KEY}')])
        self.assertIsNone(credentials.get(self.base))

    def test_offline_the_copy_is_gone_and_the_user_is_told_to_revoke_on_the_web(self):
        import httpx
        self.sign_in_stored()
        self.run_dialog(True)

        def handler(request):
            raise httpx.ConnectError('down', request=request)

        panel = self.panel()
        with mock.patch.object(api_account.app_sign_in, 'make_client',
                               lambda url=None: httpx.Client(transport=httpx.MockTransport(handler))):
            panel.sign_out_button.click()
            # The key's removal refreshes the panel to signed_out first; the notice comes with
            # the sign-out's result a moment later, so wait for both (it raced on a loaded box).
            self.assertTrue(wait_until(lambda: panel.state == 'signed_out'
                                       and not panel.notice.isHidden()))
        self.assertIsNone(credentials.get(self.base))
        self.assertFalse(panel.notice.isHidden())
        self.assertIn('網頁', panel.notice.text())
        self.assertIn('撤銷', panel.notice.text())

    def test_the_manage_button_opens_the_keys_page_of_the_account_service(self):
        self.sign_in_stored()
        panel = self.panel()
        panel.web_button.click()
        self.assertEqual(self.opened, ['https://whisper.example.com/keys'])

    def test_the_manage_button_has_the_external_link_icon_not_a_glyph(self):
        self.sign_in_stored()
        panel = self.panel()
        self.assertIsNotNone(panel.web_button.icon_rect())
        for glyph in '↗▸●✕':
            self.assertNotIn(glyph, panel.web_button.text())


class StorageTest(PanelCase):
    def test_a_hand_typed_key_is_described_and_can_be_removed(self):
        credentials.store(self.base, KEY)
        panel = self.panel()
        self.assertEqual(panel.state, 'key_saved')
        self.assertIn('已儲存', panel.findChild(QLabel, 'api_account_status').text())
        self.assertEqual(self.buttons(panel)['remove'], True)
        self.assertEqual(self.buttons(panel)['sign_out'], False)
        self.assertEqual((panel.remove_button.kind, panel.sign_out_button.kind), ('red', 'default'))
        panel.remove_button.click()
        self.assertIsNone(credentials.get(self.base))
        self.assertEqual(panel.state, 'signed_out')

    def test_a_hand_typed_key_on_a_server_without_accounts(self):
        self.advertise(None)
        credentials.store(self.base, KEY)
        panel = self.panel()
        self.assertEqual(panel.state, 'key_saved')
        self.assertTrue(self.buttons(panel)['remove'])

    def test_the_storage_line_names_the_backend(self):
        credentials.store(self.base, KEY)
        panel = self.panel()
        self.assertIn('系統金鑰圈', panel.findChild(QLabel, 'api_account_storage').text())
        with mock.patch.object(credentials, 'known_backend',
                               return_value=credentials.Backend('windows', None)), \
                mock.patch.object(credentials, 'peek',
                                  return_value=(KEY, credentials.Backend('windows', None))):
            panel.refresh()
        self.assertIn('Windows 認證管理員', panel.findChild(QLabel, 'api_account_storage').text())

    def test_the_environment_variable_notice(self):
        os.environ['OPENAI_API_KEY'] = 'sk-from-env-not-shown'
        self.base = 'https://api.openai.com/v1'      # #132: the variable is OpenAI's alone
        panel = self.panel()
        self.assertFalse(panel.notice.isHidden())
        self.assertIn('目前使用環境變數 OPENAI_API_KEY 的值，這頁的金鑰不會生效。', panel.notice.text())
        self.assertNotIn('sk-from-env-not-shown', panel.notice.text())

    def test_no_environment_variable_notice_for_a_server_it_is_not_sent_to(self):
        # #132: the key on this page IS what is used for this server, so the page must not say
        # the variable overrides it
        os.environ['OPENAI_API_KEY'] = 'sk-from-env-not-shown'
        panel = self.panel()
        self.assertNotIn('OPENAI_API_KEY', panel.notice.text())

    def test_the_file_backend_notice_names_the_file(self):
        keyring.set_keyring(keyring.backends.fail.Keyring())
        credentials.reset()
        credentials.store(self.base, KEY)
        panel = self.panel()
        self.assertFalse(panel.notice.isHidden())
        self.assertIn('沒有可用的系統金鑰圈', panel.notice.text())
        self.assertIn(self.file, panel.notice.text())
        self.assertIn('只有你的帳號能讀取', panel.notice.text())
        self.assertIn('檔案', panel.findChild(QLabel, 'api_account_storage').text())

    def test_the_file_backend_notice_stays_even_before_any_key_is_stored(self):
        keyring.set_keyring(keyring.backends.fail.Keyring())
        credentials.reset()
        credentials.backend()
        self.assertIn('沒有可用的系統金鑰圈', self.panel().notice.text())

    def test_a_working_keyring_shows_no_notice(self):
        credentials.store(self.base, KEY)
        self.assertTrue(self.panel().notice.isHidden())

    def test_a_failed_migration_shows_why(self):
        with mock.patch.object(credentials, 'migration_problem', return_value='disk full'):
            panel = self.panel()
        self.assertFalse(panel.notice.isHidden())
        self.assertIn('disk full', panel.notice.text())
        self.assertIn('搬進', panel.notice.text())

    def test_the_notices_stack_in_priority_order_not_replace_each_other(self):
        os.environ['OPENAI_API_KEY'] = 'x'
        self.base = 'https://api.openai.com/v1'
        keyring.set_keyring(keyring.backends.fail.Keyring())
        credentials.reset()
        credentials.backend()
        text = self.panel().notice.text()
        self.assertIn('OPENAI_API_KEY', text)
        self.assertIn('沒有可用的系統金鑰圈', text)


class KeyHealthTest(PanelCase):
    """A6: a key the server refused (or past its end), and one about to expire."""
    NOW = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=datetime.timezone.utc)
    INVALID = '這把金鑰已失效（被撤銷或已到期），請重新登入。'

    def setUp(self):
        super().setUp()
        self.clock = lambda: self.NOW

    def panel(self):
        made = api_account.ApiAccountPanel(base_url=lambda: self.base, clock=self.clock)
        self.addCleanup(made.deleteLater)
        made.refresh()
        return made

    def expires_in(self, **delta):
        return (self.NOW + datetime.timedelta(**delta)).strftime('%Y-%m-%dT%H:%M:%SZ')

    def signed_in_until(self, **delta):
        credentials.store(self.base, KEY)
        app_sign_in.remember(self.base, key_id=42, prefix='wn_SENTINE', via='app',
                             expires=self.expires_in(**delta), device_name='DESKTOP-01',
                             accounts_url=ACCOUNTS['url'])

    def test_a_key_the_server_refused_says_so_and_offers_to_sign_in_again(self):
        self.signed_in_until(days=100)
        app_sign_in.mark_invalid(self.base)
        panel = self.panel()
        self.assertFalse(panel.notice.isHidden())
        self.assertIn(self.INVALID, panel.notice.text())
        self.assertTrue(self.buttons(panel)['sign_in'])

    def test_an_app_key_past_its_end_reads_as_invalid_without_asking_the_server(self):
        self.signed_in_until(days=-1)
        with mock.patch.object(server_version, 'probe') as probe:
            panel = self.panel()
        self.assertIn(self.INVALID, panel.notice.text())
        self.assertTrue(self.buttons(panel)['sign_in'])
        probe.assert_not_called()

    def test_a_key_within_seven_days_of_its_end_shows_the_date_in_a_warning(self):
        self.signed_in_until(days=5)
        panel = self.panel()
        date = app_sign_in.local_date(self.expires_in(days=5))
        self.assertFalse(panel.notice.isHidden())
        self.assertEqual(panel.notice.variant(), 'warning')
        self.assertIn(f'將在 {date} 到期（還有 5 天）', panel.notice.text())
        self.assertNotIn(self.INVALID, panel.notice.text())
        self.assertFalse(self.buttons(panel)['sign_in'])    # still a working key

    def test_the_warning_starts_at_seven_days_and_not_before(self):
        self.signed_in_until(days=7)
        self.assertIn('還有 7 天', self.panel().notice.text())
        self.signed_in_until(days=8)
        self.assertTrue(self.panel().notice.isHidden())

    def test_a_hand_typed_key_has_no_end_to_warn_of(self):
        credentials.store(self.base, KEY)
        app_sign_in.remember(self.base, key_id=1, prefix='sk-SENTI', via='manual',
                             expires=self.expires_in(days=2), device_name='',
                             accounts_url=ACCOUNTS['url'])
        self.assertTrue(self.panel().notice.isHidden())

    def test_without_a_stored_key_there_is_nothing_to_call_invalid(self):
        app_sign_in.mark_invalid(self.base)         # a marker left over from a key that is gone
        panel = self.panel()
        self.assertEqual(panel.state, 'signed_out')
        self.assertTrue(panel.notice.isHidden())

    def test_signing_in_again_ends_the_message(self):
        self.signed_in_until(days=100)
        app_sign_in.mark_invalid(self.base)
        panel = self.panel()
        self.assertIn(self.INVALID, panel.notice.text())

        def finish(attempt, http=None):
            credentials.store(self.base, KEY)
            return app_sign_in.remember(self.base, key_id=43, prefix='wn_SENTINE', via='app',
                                        expires=self.expires_in(days=180), device_name='DESKTOP-01',
                                        accounts_url=ACCOUNTS['url'])

        with mock.patch.object(api_account.app_sign_in, 'finish', finish):
            panel.sign_in_button.click()
        self.assertTrue(wait_until(lambda: panel.attempt is None and panel.notice.isHidden()))
        self.assertNotIn(self.INVALID, panel.notice.text())

    def test_the_browser_is_not_opened_by_a_key_that_went_bad(self):
        self.signed_in_until(days=-1)
        self.panel()
        self.assertEqual(self.opened, [])

    def test_a_key_the_server_never_refused_says_nothing_of_the_kind(self):
        self.signed_in_until(days=100)
        panel = self.panel()
        self.assertTrue(panel.notice.isHidden())
        self.assertFalse(self.buttons(panel)['sign_in'])


class InTheSettingsWindowTest(PanelCase):
    API_KEY ='model_options.api.api_key'
    BASE_URL = 'model_options.api.base_url'

    def window(self):
        from test_settings_widgets import patched_config
        from whisperwriter.ui import settings_window as sw
        from whisperwriter.utils import ConfigManager
        patched_config(self)
        patch = mock.patch.object(ConfigManager, 'save_config')
        patch.start()
        self.addCleanup(patch.stop)
        ConfigManager.set_config_value(self.base, 'model_options', 'api', 'base_url')
        ConfigManager.set_config_value(True, 'model_options', 'use_api')     # the block is shown
        window = sw.SettingsWindow()
        self.addCleanup(self.dispose, window)
        window.show()
        return window

    @staticmethod
    def dispose(window):
        from PySide6.QtCore import QCoreApplication, QEvent
        window.hide()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_the_window_attaches_the_panel_to_the_api_key_and_it_follows_the_base_url(self):
        window = self.window()
        setting = window.settings[self.API_KEY]
        self.assertIsInstance(setting.panel, api_account.ApiAccountPanel)
        self.assertIn(setting.panel, window.panels)
        self.assertEqual(setting.panel.state, 'signed_out')
        window.settings[self.BASE_URL].widget.setText('https://api.openai.com/v1')
        self.assertTrue(wait_until(lambda: setting.panel.state == 'plain'))
        window.settings[self.BASE_URL].widget.setText(self.base)
        self.assertTrue(wait_until(lambda: setting.panel.state == 'signed_out'))

    def test_the_panel_sits_right_under_the_key_field_and_goes_with_it(self):
        window = self.window()
        setting = window.settings[self.API_KEY]
        self.assertEqual(setting.panel.parentWidget(), setting.field.parentWidget())
        layout = setting.field.parentWidget().layout()
        self.assertEqual(layout.indexOf(setting.panel), layout.indexOf(setting.field) + 1)

    def test_the_key_field_stays_a_password_box_that_never_shows_a_key(self):
        self.sign_in_stored()
        window = self.window()
        widget = window.settings[self.API_KEY].widget
        self.assertEqual(widget.text(), '')
        self.assertEqual(widget.echoMode(), QLineEdit.Password)

    def test_a_public_http_address_is_refused_with_a_key_in_the_connection_files_words(self):
        # #355
        window = self.window()
        base = window.settings[self.BASE_URL]
        key = window.settings[self.API_KEY].widget
        base.widget.setText('http://whisper.example.com/v1')
        self.assertEqual(window.invalid_settings(), [], 'no key: the address stays allowed')
        key.setText('sk-SENTINEL')
        self.assertEqual([(s.path, message) for s, message in window.invalid_settings()], [(
            self.BASE_URL,
            '伺服器位址對 whisper.example.com 使用不加密的 http，而它不是這台電腦或你的區域網路。'
            '這種位址只接受 https。\n請改用 https 或區域網路內的位址，或移除金鑰。')])
        self.assertIsNone(window.apply_settings())
        self.assertEqual(self.fake.data, {}, 'no key was stored')
        base.widget.setText('http://192.168.1.5:8000/v1')
        self.assertEqual(window.invalid_settings(), [], 'the local network')

    def test_typing_the_key_or_the_address_says_it_at_once(self):
        """#355 with #337: an edit checks its own field only, but these two are judged together."""
        window = self.window()
        base, key = window.settings[self.BASE_URL], window.settings[self.API_KEY].widget
        base.widget.setText('http://whisper.example.com/v1')
        self.assertTrue(window.ok_button.isEnabled(), 'no key')
        key.setText('sk-SENTINEL')
        self.assertFalse(window.ok_button.isEnabled())
        self.assertIn('https', window.messages[self.BASE_URL])
        key.setText('')
        self.assertTrue(window.ok_button.isEnabled())
        key.setText('sk-SENTINEL')
        base.widget.setText('https://whisper.example.com/v1')
        self.assertTrue(window.ok_button.isEnabled())
        base.widget.setText('http://whisper.example.com/v1')
        self.assertFalse(window.ok_button.isEnabled())

    def test_a_saved_key_refuses_it_too_until_the_key_is_cleared(self):
        credentials.store('http://whisper.example.com/v1', KEY)
        window = self.window()
        window.settings[self.BASE_URL].widget.setText('http://whisper.example.com/v1')
        self.assertEqual([s.path for s, _ in window.invalid_settings()], [self.BASE_URL])
        panel = window.settings[self.API_KEY].panel
        self.assertTrue(wait_until(lambda: panel.state == 'key_saved'))
        self.assertFalse(window.ok_button.isEnabled())
        panel.remove_button.click()
        self.assertTrue(window.ok_button.isEnabled())

    def test_a_key_saved_with_an_empty_address_is_the_one_a_dictation_takes(self):
        # #355: an empty Base URL means the OpenAI API
        window = self.window()
        window.settings[self.BASE_URL].widget.setText('')
        window.settings[self.API_KEY].widget.setText(KEY)
        window.apply_settings()
        self.assertEqual(credentials.effective_key('https://api.openai.com/v1')[0], KEY)

    def test_a_key_that_cannot_be_removed_stays_on_the_page_which_says_so(self):
        # #355: the keyring is left alone after a slow answer
        credentials.store(self.base, KEY)
        window = self.window()
        panel = window.settings[self.API_KEY].panel
        self.assertTrue(wait_until(lambda: panel.state == 'key_saved'))
        with mock.patch.object(credentials, '_blocked_until', time.monotonic() + 600):
            panel.remove_button.click()
            self.assertEqual(panel.state, 'key_saved')
            self.assertIn('無法從認證儲存區移除金鑰', panel.notice.text())
        self.assertEqual(list(self.fake.data.values()), [KEY])

    def test_signing_in_refreshes_the_key_field_placeholder(self):
        window = self.window()
        widget = window.settings[self.API_KEY].widget
        self.assertEqual(widget.placeholderText(), '')
        credentials.store(self.base, KEY)
        window.settings[self.API_KEY].panel.refresh()
        self.assertIn('已儲存', widget.placeholderText())


if __name__ == '__main__':
    unittest.main()
