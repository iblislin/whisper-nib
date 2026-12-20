# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account block of Settings > API (#48; the design is docs/superpowers/specs/2026-12-11-app-
sign-in-design.md, 〈設定 › API 頁的介面草稿〉, kept consistent with #67's planned layout on the same
page: connection, key, then 「還沒有自己的伺服器？」). It sits right under the API key field as that
field's `ui(panel='api_account')` (model_list.PANELS), follows the Base URL the form shows, and
never shows a key.

What it says, by state (`.state`):

    plain        a server that offers no sign-in (the OpenAI API, an unprobed or a plain server) and
                 no key saved: nothing to show (the key field above is all there is)
    signed_out   the server advertises the account service: 「尚未登入。」 [登入…], and a hint that a
                 key can still be typed by hand
    waiting      the browser was opened: 「已在瀏覽器開啟 <host> 的登入頁面…」 [取消] [複製登入連結]
    signed_in    「已登入：金鑰 wn_AbCdEfGh…（<裝置>），<日期> 到期」, where it is stored,
                 [登出…] [在網頁管理我的金鑰]
    key_saved    a hand-typed key: 「已儲存 API key」, where it is stored, [清除]
    unavailable  the server advertises sign-in but not safely (another host, not https, switched off):
                 the reason, and that a key can be typed by hand

and, as one warning block under any of them: that the environment variable OPENAI_API_KEY overrides
the key of this page (only when the server is the OpenAI API, #132), that there is no system keyring so the key sits in a file (and where), that an
earlier plaintext key could not be moved yet (and why), and what the last action failed with.

The sign-in and the sign-out wait on a worker thread (`app_sign_in.finish` blocks until the browser
answers); the result comes back through a queued signal, so the window never stops. Every text a
server could influence is a fixed sentence (app_sign_in.SignInFailed); a key is only ever in the
credential store.
"""
import collections
import threading
from urllib.parse import urlsplit

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from whisperwriter import app_sign_in
from whisperwriter import credentials
from whisperwriter import icons
from whisperwriter import key_health
from whisperwriter import server_version
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Message, Toggle
from whisperwriter.ui.widgets.content_modal import ContentModal
from whisperwriter.ui.widgets.modal import ACCEPT, REJECT
from whisperwriter.ui import theme
from whisperwriter.ui.stylesheet import PRIMARY_VARIANT, ROLE
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.flow_layout import FlowLayout
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

CONTEXT = 'api_account'
EDIT_DEBOUNCE_MS = 400   # after the last keystroke in the Base URL field
RETRY_MS = 500           # a /health probe or a store read that is still running is looked at again
MAX_RETRIES = 20

TITLE = QT_TRANSLATE_NOOP('api_account', 'Account')
SIGNED_OUT = QT_TRANSLATE_NOOP('api_account', 'Not signed in.')
HINT_MANUAL = QT_TRANSLATE_NOOP('api_account', 'Or enter an API key by hand above.')
WAITING = QT_TRANSLATE_NOOP(
    'api_account',
    'The sign-in page of {host} is open in your browser; when you finish there you are brought '
    'back here.')
SIGNED_IN = QT_TRANSLATE_NOOP('api_account', 'Signed in: key {prefix}… ({device}), expires {date}')
SIGNED_IN_NO_DEVICE = QT_TRANSLATE_NOOP('api_account', 'Signed in: key {prefix}…, expires {date}')
KEY_SAVED = QT_TRANSLATE_NOOP('api_account', 'An API key is saved.')
STORED_IN = QT_TRANSLATE_NOOP('api_account', 'Stored in: {where}')
ENV_NOTICE = QT_TRANSLATE_NOOP(
    'api_account',
    'The value of the environment variable OPENAI_API_KEY is in use; a key on this page has no '
    'effect.')
FILE_NOTICE = QT_TRANSLATE_NOOP(
    'api_account',
    'This computer has no usable system keyring (Secret Service). The key is kept in {path}, '
    'readable only by your account.')
MIGRATION_NOTICE = QT_TRANSLATE_NOOP(
    'api_account',
    'The key of an earlier version could not be moved to the credential store yet: {reason}')
KEY_INVALID = QT_TRANSLATE_NOOP(
    'api_account', 'This key is no longer valid (revoked or expired). Please sign in again.')
KEY_EXPIRING = QT_TRANSLATE_NOOP(
    'api_account', 'This key expires on {date} ({days} days left). Please sign in again before then.')
BROWSER_FAILED = QT_TRANSLATE_NOOP(
    'api_account',
    'The browser could not be opened. Press "Copy sign-in link" and open it yourself.')
NOT_REVOKED = QT_TRANSLATE_NOOP(
    'api_account',
    'The key was removed from this computer, but the server could not be reached, so it was not '
    'revoked there. Revoke it on the web page.')
REMOVE_FAILED = QT_TRANSLATE_NOOP(
    'api_account', 'The key could not be removed from the credential store.')
SIGN_IN = QT_TRANSLATE_NOOP('api_account', 'Sign in…')
CANCEL = QT_TRANSLATE_NOOP('api_account', 'Cancel')
COPY_LINK = QT_TRANSLATE_NOOP('api_account', 'Copy sign-in link')
SIGN_OUT = QT_TRANSLATE_NOOP('api_account', 'Sign out…')
MANAGE = QT_TRANSLATE_NOOP('api_account', 'Manage my keys on the web')
CLEAR = QT_TRANSLATE_NOOP('api_account', 'Clear')
MODAL_TITLE = QT_TRANSLATE_NOOP('api_account', 'Sign out')
MODAL_TEXT = QT_TRANSLATE_NOOP('api_account', 'Sign out?')
MODAL_REVOKE = QT_TRANSLATE_NOOP('api_account', 'Also revoke this key on the server (recommended)')


# state: 'invalid' | 'expiring'; days: whole days left (expiring); date: the local date of the end
KeyProblem = collections.namedtuple('KeyProblem', 'state days date')


def tr(text):
    return translate(CONTEXT, text)


class SignOutModal(ContentModal):
    """「要登出嗎？」 with the revoke choice, checked by default (decision 4)."""

    def __init__(self, parent=None):
        super().__init__(tr(MODAL_TITLE), tr(MODAL_TEXT), parent)
        self.revoke_toggle = Toggle(tr(MODAL_REVOKE), checked=True)
        self.revoke_toggle.setObjectName('api_account_revoke_toggle')
        self.content_layout.addWidget(self.revoke_toggle)
        self.add_action(tr(CANCEL), REJECT)
        self.confirm_button = self.add_action(tr(MODAL_TITLE), ACCEPT, primary=True)

    def accept_sign_out(self):
        self._finish(ACCEPT)

    def confirmed(self):
        return self.clicked_role() == ACCEPT

    def revoke(self):
        return self.revoke_toggle.isChecked()


class ApiAccountPanel(QWidget):
    """See the module docstring. `base_url()` is the Base URL the form shows now; `setting` is the
    API key's Setting when the window made this panel (its field is told when the key changes)."""

    changed = Signal()

    def __init__(self, base_url=None, setting=None, clock=None, parent=None):
        super().__init__(parent)
        self.base_url = base_url or (lambda: '')
        self.setting = setting
        self.clock = clock                # () -> aware datetime; None: the real time (the tests')
        self.state = 'plain'
        self.attempt = None
        self._transient = ''              # what the last action said
        self._busy = False
        self._problem = None              # KeyProblem of the stored key, see _key_problem
        self._retries = 0
        base = max(1, self.fontInfo().pixelSize())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.LABELS_GAP_EM, base))
        self.title = QLabel(tr(TITLE))
        self.title.setObjectName('api_account_title')
        self.title.setProperty(ROLE, 'field-label')
        layout.addWidget(self.title)
        self.status = self._line('api_account_status', layout)
        self.storage = self._line('api_account_storage', layout)
        self.hint = self._line('api_account_hint', layout)
        self.notice = Message(None, '', variant='warning')
        self.notice.setObjectName('api_account_notice')
        self.notice.content.setTextFormat(Qt.PlainText)
        self.notice.hide()
        layout.addWidget(self.notice)
        self.buttons_holder = QWidget()
        buttons = FlowLayout(self.buttons_holder, spacing=theme.px(theme.LABELS_GAP_EM * 2, base))
        self.sign_in_button = self._button('sign_in', SIGN_IN, self.sign_in, buttons, primary=True)
        self.cancel_button = self._button('cancel', CANCEL, self.cancel_attempt, buttons)
        self.copy_link_button = self._button('copy_link', COPY_LINK, self.copy_link, buttons,
                                             icon='copy')
        self.sign_out_button = self._button('sign_out', SIGN_OUT, self.sign_out, buttons)
        self.web_button = self._button('web', MANAGE, self.open_keys_page, buttons,
                                       icon='arrow-square-out')
        self.remove_button = self._button('remove', CLEAR, self.remove_key, buttons)
        layout.addWidget(self.buttons_holder)
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(lambda: self.refresh(auto=True))
        self._edit_timer = QTimer(self)
        self._edit_timer.setSingleShot(True)
        self._edit_timer.timeout.connect(self.refresh)
        self._relay = WorkerRelay()       # no parent; the worker holds it, never the panel (#134)
        self._relay.ready.connect(self._answered)
        self.refresh()

    # building --------------------------------------------------------------------------------
    @staticmethod
    def _line(name, layout):
        label = QLabel()
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if name != 'api_account_status':      # the status is the block's one line of plain text
            label.setProperty(ROLE, 'field-hint')
        layout.addWidget(label)
        return label

    def _button(self, name, text, slot, layout, primary=False, icon=None):
        button = QPushButton(tr(text))
        button.setObjectName(f'api_account_{name}_button')
        button.setAutoDefault(False)
        if primary:
            theme.mark(button, PRIMARY_VARIANT)
        if icon:
            side = max(1, button.fontInfo().pixelSize())
            button.setIcon(icons.icon(icon, side, qcolor(theme.BUTTON_TEXT)))
            button.setIconSize(QSize(side, side))
        button.clicked.connect(lambda _checked=False: slot())
        layout.addWidget(button)
        return button

    # the state -------------------------------------------------------------------------------
    def refresh(self, auto=False):
        """Recompute what is shown from the Base URL, the probe cache, the credential cache and the
        remembered account. Never waits: a probe or a read still running is looked at again in
        RETRY_MS (at most MAX_RETRIES times)."""
        if not auto:
            self._retries = 0
        base_url = self.base_url()
        parts = urlsplit(base_url)
        if (not server_version.is_openai(base_url) and parts.scheme in ('http', 'https')
                and parts.hostname):
            server_version.prefetch(base_url)       # a half-typed address is never probed
        reason = app_sign_in.unavailable_reason(base_url)
        cached = credentials.peek(base_url)
        pending = cached is None or (reason == 'no_accounts' and server_version.in_flight(base_url))
        if cached is None:
            credentials.prefetch(base_url)
        key, backend = cached if cached else (None, None)
        account = app_sign_in.account(base_url) if key else None
        if self.attempt is not None:
            self.state = 'waiting'
        elif key and account is not None and account.via == 'app':
            self.state = 'signed_in'
        elif key:
            self.state = 'key_saved'
        elif reason is None:
            self.state = 'signed_out'
        elif reason == 'no_accounts':
            self.state = 'plain'
        else:
            self.state = 'unavailable'
        self._problem = self._key_problem(base_url) if key else None
        self._show(base_url, reason, backend, account)
        self._refresh_key_placeholder(base_url)
        if pending and self._retries < MAX_RETRIES:
            self._retries += 1
            self._retry_timer.start(RETRY_MS)

    def schedule_refresh(self):
        """refresh() after the Base URL stopped changing (a keystroke is not a new server)."""
        self._edit_timer.start(EDIT_DEBOUNCE_MS)

    def _refresh_key_placeholder(self, base_url=None):
        """The key field's placeholder (「已儲存…」 / the environment override) follows the key."""
        widget = getattr(self.setting, 'widget', None)
        if widget is not None and hasattr(widget, 'setPlaceholderText'):
            from whisperwriter.ui import settings_window
            widget.setPlaceholderText(settings_window.key_placeholder(base_url))

    def _show(self, base_url, reason, backend, account):
        state = self.state
        idle = not self._busy
        self.status.setText(self._status_text(base_url, account))
        self.status.setVisible(state in ('signed_out', 'waiting', 'signed_in', 'key_saved'))
        where = (credentials.backend_label(backend.name) if backend is not None else '')
        self.storage.setText(tr(STORED_IN).format(where=where))
        self.storage.setVisible(state in ('signed_in', 'key_saved') and bool(where))
        self.hint.setText(tr(HINT_MANUAL))
        self.hint.setVisible(state == 'signed_out')
        # a key that no longer works is replaced by signing in again, so the button is there too
        offered = (state in ('signed_out', 'key_saved')
                   or (state == 'signed_in' and self._problem is not None
                       and self._problem.state == 'invalid')) and reason is None
        self.sign_in_button.setVisible(offered)
        self.sign_in_button.setEnabled(idle)
        self.cancel_button.setVisible(state == 'waiting')
        self.copy_link_button.setVisible(state == 'waiting')
        self.sign_out_button.setVisible(state == 'signed_in')
        self.sign_out_button.setEnabled(idle)
        self.web_button.setVisible(state == 'signed_in' and bool(self._accounts_url(base_url, account)))
        self.remove_button.setVisible(state == 'key_saved')
        self.remove_button.setEnabled(idle)
        self.buttons_holder.setVisible(any(not b.isHidden() for b in (
            self.sign_in_button, self.cancel_button, self.copy_link_button, self.sign_out_button,
            self.web_button, self.remove_button)))
        self._show_notice(reason, base_url)
        self.title.setVisible(any(not w.isHidden() for w in (
            self.status, self.storage, self.hint, self.notice, self.buttons_holder)))

    def _status_text(self, base_url, account):
        state = self.state
        if state == 'signed_out':
            return tr(SIGNED_OUT)
        if state == 'waiting':
            host = urlsplit(self.attempt.accounts_url).netloc if self.attempt else ''
            return tr(WAITING).format(host=host)
        if state == 'signed_in':
            text = SIGNED_IN if account.device_name else SIGNED_IN_NO_DEVICE
            return tr(text).format(prefix=account.prefix, device=account.device_name,
                                   date=app_sign_in.local_date(account.expires))
        if state == 'key_saved':
            return tr(KEY_SAVED)
        return ''

    def _key_problem(self, base_url):
        """KeyProblem of the key of this server (key_health): 'invalid' (the server refused it, or
        an app key is past its end) or 'expiring' (within 7 days), None when nothing is wrong."""
        if app_sign_in.is_invalid(base_url):
            return KeyProblem('invalid', 0, '')
        now = self.clock() if self.clock is not None else None
        found = key_health.expiry(base_url, now)
        if found.state == 'expired':
            return KeyProblem('invalid', 0, found.date)
        if found.state == 'expiring':
            return KeyProblem('expiring', found.days, found.date)
        return None

    def _show_notice(self, reason, base_url):
        lines = []
        if self._transient:
            lines.append(self._transient)
        if self._problem is not None:
            if self._problem.state == 'invalid':
                lines.append(tr(KEY_INVALID))
            else:
                lines.append(tr(KEY_EXPIRING).format(days=self._problem.days,
                                                     date=self._problem.date))
        if reason in app_sign_in.UNAVAILABLE_TEXTS and reason != 'no_accounts':
            lines.append(translate('sign_in', app_sign_in.UNAVAILABLE_TEXTS[reason]))
        if credentials.env_key_applies(base_url):      # #132: only the OpenAI API uses it
            lines.append(tr(ENV_NOTICE))
        problem = credentials.migration_problem()
        if problem:
            lines.append(tr(MIGRATION_NOTICE).format(reason=problem))
        backend = credentials.known_backend()
        if backend is not None and backend.name == 'file':
            lines.append(tr(FILE_NOTICE).format(path=backend.path))
        self.notice.setText('\n\n'.join(lines))
        self.notice.setVisible(bool(lines))

    @staticmethod
    def _accounts_url(base_url, account):
        if account is not None and account.accounts_url:
            return account.accounts_url
        advert = server_version.accounts(base_url)
        return advert['url'] if advert else ''

    # actions ---------------------------------------------------------------------------------
    def sign_in(self):
        if self.attempt is not None or self._busy:
            return
        base_url = self.base_url()
        self._transient = ''
        try:
            attempt = app_sign_in.sign_in_url(base_url)
        except app_sign_in.SignInUnavailable:
            self.refresh()
            return
        self.attempt = attempt
        if not QDesktopServices.openUrl(QUrl(attempt.url)):
            self._transient = tr(BROWSER_FAILED)
        self._start('sign_in', lambda: app_sign_in.finish(attempt))
        self.refresh()

    def cancel_attempt(self):
        """End the wait: the listener closes, the worker returns 'cancelled'."""
        if self.attempt is not None:
            self.attempt.listener.cancel()

    def copy_link(self):
        if self.attempt is not None:
            QGuiApplication.clipboard().setText(self.attempt.url)

    def sign_out(self):
        if self._busy or self.attempt is not None:
            return
        modal = SignOutModal(self)
        modal.exec()
        confirmed, revoke = modal.confirmed(), modal.revoke()
        modal.deleteLater()
        if not confirmed:
            return
        base_url = self.base_url()
        self._transient = ''
        self._start('sign_out', lambda: app_sign_in.sign_out(base_url, revoke_on_server=revoke))
        self.refresh()

    def remove_key(self):
        """Clear a hand-typed key at once (the field above never shows it, so it cannot be
        emptied there)."""
        if self._busy:
            return
        base_url = self.base_url()
        self._transient = ''
        try:
            credentials.delete(base_url)
            app_sign_in.forget(base_url)
        except credentials.CredentialError:
            self._transient = tr(REMOVE_FAILED)
        self._after_change()

    def open_keys_page(self):
        base_url = self.base_url()
        url = self._accounts_url(base_url, app_sign_in.account(base_url))
        if url:
            QDesktopServices.openUrl(QUrl(url.rstrip('/') + '/keys'))

    # the worker ------------------------------------------------------------------------------
    def _start(self, kind, work):
        """Run `work()` on a worker thread. `work` runs there too, so it must not hold the panel."""
        self._busy = kind == 'sign_out'
        threading.Thread(target=self._work, args=(kind, work, self._relay),
                         name=f'api-account-{kind}', daemon=True).start()

    @staticmethod
    def _work(kind, work, relay):             # the worker thread: it holds no widget (#131)
        try:
            result, error = work(), None
        except Exception as caught:           # reported as a fixed sentence by _on_done
            result, error = None, caught
        relay.deliver((kind, result, error))

    def _answered(self, answer):
        self._on_done(*answer)

    def _on_done(self, kind, result, error):
        self._busy = False
        if kind == 'sign_in':
            self.attempt = None
            self._transient = ''
            if isinstance(error, app_sign_in.SignInFailed):
                if error.reason != 'cancelled':
                    self._transient = str(error)
            elif error is not None:
                self._transient = str(app_sign_in.SignInFailed('rejected'))
        elif kind == 'sign_out':
            if isinstance(error, credentials.CredentialError):
                self._transient = tr(REMOVE_FAILED)
            elif error is not None:
                self._transient = tr(REMOVE_FAILED)
            elif result is not None and result.attempted and not result.revoked:
                self._transient = tr(NOT_REVOKED)
        self._after_change()

    def _after_change(self):
        """The key or the account changed: redraw, and let the key field drop its placeholder or
        take a new one."""
        self.refresh()
        window = self.setting.window if self.setting is not None else None
        if window is not None and hasattr(window, 'clear_secret_fields'):
            window.clear_secret_fields()
        self.changed.emit()


def attach(setting):
    """The panel for `setting` (the API key): it reads the Base URL the form shows and refreshes
    when that field changes. model_list.PANELS['api_account']."""
    window = setting.window
    panel = ApiAccountPanel(base_url=lambda: window.shown_value('model_options.api.base_url') or '',
                            setting=setting)
    panel.setObjectName(f'{setting.prefix}_account')
    margins = setting.field.layout().contentsMargins()
    panel.layout().setContentsMargins(margins.left(), 0, margins.right(), 0)
    base = window.settings.get('model_options.api.base_url')
    if base is not None:
        for signal in base.changed_signals():
            signal.connect(lambda *_: panel.schedule_refresh())
    return panel
