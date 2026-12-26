# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Signing in to the app's own server from the app (#48; the design is
docs/superpowers/specs/2026-12-11-app-sign-in-design.md, RFC 8252 loopback redirect + PKCE).

The flow, from the app's side:

1. `sign_in_url(base_url)` makes a `state` and a PKCE `code_verifier` (`secrets.token_urlsafe`),
   opens the loopback listener (sign_in_loopback) and returns an Attempt whose `.url` is the
   account service's `/app/authorize` page: `redirect_uri`, `state`, `code_challenge` (S256),
   `code_challenge_method` and `device_name`, and nothing else. The caller opens it in the browser.
2. `finish(attempt)` waits for the redirect (it blocks: run it on a worker thread), redeems the
   one-time code at `POST /app/token` together with the verifier, stores the key in the credential
   store (credentials.store reads it back), and only THEN revokes the previous app key of this
   server at `POST /app/revoke`, so a failure at any point leaves the old key working.
3. `sign_out(base_url)` revokes the key on the server when asked and reachable, then deletes the
   local copy. Offline, it still deletes the local copy and says the revoke did not happen.

The account service must be at the SAME ORIGIN as the API (decision 1) and https, or http on a
loopback address (the service's own `_public_url_allowed` rule): a hostile `/health` therefore
cannot make the app send a one-time code or a key to another host. Redirects are never followed,
and no text from a server reply is ever put in an exception or a log: a SignInFailed carries a
reason word and a fixed sentence. The key, the code, the state and the verifier are never logged.

The non-secret facts about the signed-in key (id, prefix, expiry, how it was obtained, where the
account service is) are kept in `<user data dir>/api-accounts.json`, one entry per server origin,
0600; the key itself is only ever in the credential store.
"""
import base64
import collections
import datetime
import hashlib
import json
import logging
import os
import secrets
import socket
import threading
from urllib.parse import urlencode, urlsplit

import httpx

from whisperwriter import app_paths
from whisperwriter import bounded_http
from whisperwriter import credentials
from whisperwriter import local_http
from whisperwriter import server_version
from whisperwriter import sign_in_loopback
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

_log = logging.getLogger(__name__)

AUTHORIZE_PATH = '/app/authorize'
TOKEN_PATH = '/app/token'
REVOKE_PATH = '/app/revoke'
METADATA_FILE = 'api-accounts.json'
HTTP_TIMEOUT_S = 15.0
MAX_TOKEN_BYTES = 65536
MAX_DEVICE_NAME = 100            # the service's MAX_NAME
LOOPBACK_HOSTS = ('127.0.0.1', '::1', 'localhost')

Account = collections.namedtuple('Account', 'key_id prefix expires via device_name accounts_url')
SignOut = collections.namedtuple('SignOut', 'revoked attempted')

UNAVAILABLE_TEXTS = {
    'no_accounts': QT_TRANSLATE_NOOP(
        'sign_in', 'This server does not offer signing in from the app. Create a key on its web page '
                   'and enter it by hand.'),
    'disabled': QT_TRANSLATE_NOOP(
        'sign_in', 'Signing in from the app is turned off on this server. Create a key on its web '
                   'page and enter it by hand.'),
    'other_origin': QT_TRANSLATE_NOOP(
        'sign_in', "This server's sign-in address is not on the same host as its API address, so "
                   'for safety you cannot sign in from the app; create a key on the web page and '
                   'enter it by hand.'),
    'insecure': QT_TRANSLATE_NOOP(
        'sign_in', "This server's sign-in address is not secure (https is required), so you cannot "
                   'sign in from the app; create a key on the web page and enter it by hand.'),
}
FAILED_TEXTS = {
    'rejected': QT_TRANSLATE_NOOP(
        'sign_in', "Sign-in was not completed: the server refused the request. Press 'Sign in' "
                   'again.'),
    'denied': QT_TRANSLATE_NOOP('sign_in', 'Sign-in was not allowed in the browser.'),
    'timeout': QT_TRANSLATE_NOOP(
        'sign_in', 'No answer came from the browser within 5 minutes, so the sign-in was cancelled.'),
    'cancelled': QT_TRANSLATE_NOOP('sign_in', 'Sign-in was cancelled.'),
    'offline': QT_TRANSLATE_NOOP(
        'sign_in', 'The server could not be reached. Check the connection and try again.'),
    'bad_reply': QT_TRANSLATE_NOOP(
        'sign_in', "The server's reply was not understood. Please try again."),
    'store_failed': QT_TRANSLATE_NOOP(
        'sign_in', "The key could not be saved in this computer's credential store, so the sign-in "
                   'was undone.'),
}
DEFAULT_DEVICE_NAME = QT_TRANSLATE_NOOP('sign_in', 'This computer')


class SignInUnavailable(Exception):
    """This server cannot be signed in to from the app; `reason` is one of UNAVAILABLE_TEXTS."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason

    def __str__(self):
        return translate('sign_in', UNAVAILABLE_TEXTS[self.reason])


class SignInFailed(Exception):
    """A sign-in did not complete. `reason` is one of FAILED_TEXTS; the text is fixed and never
    holds anything the server sent."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason

    def __str__(self):
        return translate('sign_in', FAILED_TEXTS[self.reason])


class Attempt:
    """One sign-in in progress: what finish() needs. `.url` is what the browser opens."""

    def __init__(self, base_url, accounts_url, state, verifier, listener, url, device_name):
        self.base_url = base_url
        self.accounts_url = accounts_url
        self.state = state
        self.verifier = verifier
        self.listener = listener
        self.url = url
        self.device_name = device_name


# --- is it offered ----------------------------------------------------------------------------

def _loopback(host):
    return (host or '').lower().strip('[]') in LOOPBACK_HOSTS


def _check(base_url, accounts):
    """The account service's base URL for `base_url`, or SignInUnavailable."""
    if not accounts:
        raise SignInUnavailable('no_accounts')
    if not accounts.get('app_sign_in'):
        raise SignInUnavailable('disabled')
    return _check_url(base_url, accounts['url'])


def _check_url(base_url, url):
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise SignInUnavailable('insecure')
    if parts.scheme == 'http' and not _loopback(parts.hostname):
        raise SignInUnavailable('insecure')
    if credentials.origin(url) != credentials.origin(base_url):
        raise SignInUnavailable('other_origin')
    return url.rstrip('/')


def unavailable_reason(base_url):
    """None when the app can sign in to `base_url`'s server, else the reason word. Reads the
    /health cache only: no network, no port."""
    try:
        _check(base_url, server_version.accounts(base_url))
    except SignInUnavailable as error:
        return error.reason
    return None


# --- the authorize URL --------------------------------------------------------------------------

def _challenge(verifier):
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def clean_device_name(name=None):
    """A name for this computer the account service accepts (printable, at most 100 characters)."""
    if name is None:
        try:
            name = socket.gethostname()
        except OSError:
            name = ''
    name = ''.join(c for c in str(name) if c.isprintable()).strip()[:MAX_DEVICE_NAME].strip()
    return name or translate('sign_in', DEFAULT_DEVICE_NAME)


def sign_in_url(base_url, device_name=None, accounts=None):
    """Start a sign-in at the server of `base_url`: bind the loopback listener and build the
    authorize URL. Raises SignInUnavailable. The caller opens `.url` and runs finish() on a
    worker thread; whoever abandons the attempt calls `.listener.cancel()` (finish() closes it)."""
    name = clean_device_name(device_name)
    accounts_url = _check(base_url, accounts if accounts is not None else server_version.accounts(base_url))
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(32)
    listener = sign_in_loopback.Listener(state)
    query = urlencode({
        'redirect_uri': listener.redirect_uri,
        'state': state,
        'code_challenge': _challenge(verifier),
        'code_challenge_method': 'S256',
        'device_name': name,
    })
    return Attempt(base_url, accounts_url, state, verifier, listener,
                   f'{accounts_url}{AUTHORIZE_PATH}?{query}', name)


# --- redeeming, revoking ------------------------------------------------------------------------

def make_client(url=None):
    """The HTTP client for the account service: short timeouts, no redirect ever followed (a
    redirect could carry the code verifier or the key to another host). When `url` is on this
    computer, no proxy from the environment is used (#157)."""
    return httpx.Client(timeout=httpx.Timeout(HTTP_TIMEOUT_S), follow_redirects=False,
                        trust_env=local_http.trust_env(url))


def _revoke(accounts_url, key, http):
    """POST /app/revoke with `key` as the Bearer; True when the key is dead afterwards (revoked,
    or the server already refused it), False when that is not known (unreachable, a server error)."""
    try:
        reply = bounded_http.request(        # only the status counts
            http, 'POST', accounts_url + REVOKE_PATH, limit=0, whole_s=HTTP_TIMEOUT_S,
            headers={'Authorization': f'Bearer {key}'})
    except (httpx.HTTPError, OSError, ValueError) as error:
        _log.info('revoke request failed (%s)', type(error).__name__)
        return False
    return reply.status in (200, 204, 401)


def _expiry_text(value):
    """The expiry as the app keeps it: an ISO UTC timestamp. The account service sends epoch
    seconds (a number); a text is kept as it is. None for anything else."""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.datetime.fromtimestamp(
                value, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _read_token(reply):
    """(key, key_id, prefix, expires) of a /app/token reply, or SignInFailed."""
    if reply.status != 200:
        raise SignInFailed('rejected')
    body = reply.json()
    if not isinstance(body, dict):
        raise SignInFailed('bad_reply')
    key, key_id = body.get('key'), body.get('key_id')
    prefix, expires = body.get('prefix'), _expiry_text(body.get('expires'))
    if (not isinstance(key, str) or not key or not isinstance(key_id, int) or isinstance(key_id, bool)
            or not isinstance(prefix, str) or expires is None):
        raise SignInFailed('bad_reply')
    return key, key_id, prefix, expires


def finish(attempt, http=None):
    """Wait for the browser, redeem the code, store the key, revoke the previous app key.
    Returns the Account; raises SignInFailed. Blocks until the redirect, the timeout or
    `attempt.listener.cancel()`: run it on a worker thread."""
    result = attempt.listener.wait()
    if result.error is not None:
        raise SignInFailed({'access_denied': 'denied', 'timeout': 'timeout',
                            'cancelled': 'cancelled'}.get(result.error, 'rejected'))
    own = http is None
    http = http or make_client(attempt.accounts_url)
    try:
        try:
            reply = bounded_http.request(
                http, 'POST', attempt.accounts_url + TOKEN_PATH, limit=MAX_TOKEN_BYTES,
                whole_s=2 * HTTP_TIMEOUT_S, data={
                    'grant_type': 'authorization_code', 'code': result.code,
                    'code_verifier': attempt.verifier, 'redirect_uri': attempt.listener.redirect_uri})
        except (httpx.HTTPError, OSError, ValueError) as error:
            _log.info('token request failed (%s)', type(error).__name__)
            raise SignInFailed('offline') from None
        key, key_id, prefix, expires = _read_token(reply)
        previous_key = credentials.get(attempt.base_url)
        previous = account(attempt.base_url)
        try:
            credentials.store(attempt.base_url, key)
        except credentials.CredentialError as error:
            _log.warning('the new key could not be stored (%s)', type(error).__name__)
            _revoke(attempt.accounts_url, key, http)      # nobody can use it: do not leave it live
            raise SignInFailed('store_failed') from None
        new = remember(attempt.base_url, key_id=key_id, prefix=prefix, expires=expires, via='app',
                       device_name=attempt.device_name, accounts_url=attempt.accounts_url)
        if previous_key and previous_key != key and previous is not None and previous.via == 'app':
            _log.info('previous app key revoked: %s', _revoke(attempt.accounts_url, previous_key, http))
        return new
    finally:
        if own:
            http.close()


def sign_out(base_url, revoke_on_server=True, http=None):
    """Remove the key of `base_url` from this computer, revoking it on the server first when
    `revoke_on_server` and the server can be reached. Returns SignOut(revoked, attempted):
    `attempted` is whether a revoke was tried; `revoked` whether the key is dead on the server.
    A credential store that cannot delete raises credentials.CredentialError."""
    key = credentials.get(base_url)
    meta = account(base_url)
    revoked = attempted = False
    if key and revoke_on_server:
        accounts_url = None
        try:
            advert = server_version.accounts(base_url)
            accounts_url = _check_url(base_url, advert['url']) if advert else None
        except SignInUnavailable:
            accounts_url = None
        if accounts_url is None and meta is not None and meta.accounts_url:
            try:
                accounts_url = _check_url(base_url, meta.accounts_url)
            except SignInUnavailable:
                accounts_url = None
        if accounts_url is not None:
            attempted = True
            own = http is None
            http = http or make_client(accounts_url)
            try:
                revoked = _revoke(accounts_url, key, http)
            finally:
                if own:
                    http.close()
    credentials.delete(base_url)
    forget(base_url)
    return SignOut(revoked, attempted)


# --- what is remembered about the key (not the key) -----------------------------------------------

_meta_lock = threading.Lock()


def metadata_path():
    return os.path.join(app_paths.user_data_dir(), METADATA_FILE)


SECTIONS = ('accounts', 'invalid', 'reminded')


def _read_file():
    """The whole file as {section: {origin: value}}; every section is there (empty when the file
    is missing, unreadable or malformed)."""
    data = {}
    try:
        with open(metadata_path(), encoding='utf-8') as handle:
            data = json.load(handle)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        _log.warning('account details unreadable (%s)', type(error).__name__)
    if not isinstance(data, dict):
        data = {}
    return {name: data[name] if isinstance(data.get(name), dict) else {} for name in SECTIONS}


def _write_file(data):
    """Write `data` back (the file is removed when every section is empty); a failure is logged,
    never raised: the details only decorate the page, the key itself is in the credential store."""
    try:
        if any(data[name] for name in SECTIONS):
            credentials.write_private_json(metadata_path(), {'version': 1, **data})
        else:
            try:
                os.remove(metadata_path())
            except FileNotFoundError:
                pass
    except OSError as error:
        _log.warning('could not write the account details (%s)', type(error).__name__)


def account(base_url):
    """The remembered Account of the server at `base_url`, or None (also for a malformed entry)."""
    entry = _read_file()['accounts'].get(credentials.origin(base_url))
    if not isinstance(entry, dict):
        return None
    key_id = entry.get('key_id')
    strings = [entry.get(name) for name in ('prefix', 'expires', 'via', 'device_name', 'accounts_url')]
    if not isinstance(key_id, int) or isinstance(key_id, bool) or not all(isinstance(s, str) for s in strings):
        return None
    return Account(key_id, *strings)


def remember(base_url, *, key_id, prefix, expires, via, device_name, accounts_url):
    """Write the non-secret details of the key of `base_url`; returns the Account. A new key ends
    what was known about the old one: its invalid marker and its expiry reminders."""
    new = Account(key_id, prefix, expires, via, device_name, accounts_url)
    with _meta_lock:
        data = _read_file()
        origin = credentials.origin(base_url)
        data['accounts'][origin] = new._asdict()
        data['invalid'].pop(origin, None)
        data['reminded'].pop(origin, None)
        _write_file(data)
    return new


def forget(base_url):
    """Drop everything remembered about the key of `base_url` (signed out, or cleared)."""
    with _meta_lock:
        data = _read_file()
        origin = credentials.origin(base_url)
        # a list, not a generator: any() would stop at the first section that had something
        if not any([data[name].pop(origin, None) is not None for name in SECTIONS]):
            return
        _write_file(data)


# A key the server stopped accepting (key_health.check_unauthorized) stays marked until a new key
# is stored: signing in again (remember), clearing it (forget), or typing one in (clear_invalid).

def mark_invalid(base_url, now=None):
    with _meta_lock:
        data = _read_file()
        data['invalid'][credentials.origin(base_url)] = (
            now or datetime.datetime.now(datetime.timezone.utc)).strftime('%Y-%m-%dT%H:%M:%SZ')
        _write_file(data)


def is_invalid(base_url):
    return credentials.origin(base_url) in _read_file()['invalid']


def clear_invalid(base_url):
    with _meta_lock:
        data = _read_file()
        if data['invalid'].pop(credentials.origin(base_url), None) is not None:
            _write_file(data)


# The day (local date, 'YYYY-MM-DD') the expiry reminder was last shown, so it is once a day.

def reminded_on(base_url):
    value = _read_file()['reminded'].get(credentials.origin(base_url))
    return value if isinstance(value, str) else None


def set_reminded(base_url, day):
    with _meta_lock:
        data = _read_file()
        data['reminded'][credentials.origin(base_url)] = day
        _write_file(data)


def local_date(expires):
    """`2027-03-11` of an ISO timestamp (no zone: UTC), in the user's time zone; the text itself
    when it is not one (a server's own format is shown rather than guessed at)."""
    when = parse_time(expires)
    return str(expires) if when is None else when.astimezone().date().isoformat()


def parse_time(text):
    """An aware datetime of an ISO timestamp (a missing zone means UTC), or None."""
    try:
        when = datetime.datetime.fromisoformat(str(text).replace('Z', '+00:00'))
    except ValueError:
        return None
    return when if when.tzinfo is not None else when.replace(tzinfo=datetime.timezone.utc)
