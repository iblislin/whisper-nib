# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A key that stops working, and a key about to (#48, A6).

**A 401 from the server** (transcription.transcribe_api calls `report_unauthorized`): one 401 is not
a verdict, since a gateway restart, a proxy or a clock can say it too. So, on a thread of its own
(the dictation has already failed and its error is shown; nothing here delays it), the app asks for
a FRESH /health (`server_version.probe(force=True)`): a server that does not answer proves nothing
about the key. Only when it answers does the app make one authenticated `GET <base>/models`; only
when that is a 401 as well is the key marked invalid (app_sign_in.mark_invalid, persisted) and the
tray told, once per invalidation. The key of the environment variable `OPENAI_API_KEY` is not the
store's to mark, and the OpenAI API is not ours to judge. Nothing here opens the browser: signing in
again is the user's click on 「登入」 in Settings > API. At most one check runs per server at a
time, and one per RECHECK_INTERVAL_S.

**An app key's end** (decision 7: `APP_KEY_DAYS`, 180 days by default): within EXPIRY_WARNING_DAYS
of it the settings page shows the date and the tray reminds, at most once a day (the day is kept in
the account file, so a restart does not repeat it); an app key past its end reads as invalid without
asking the server. A hand-typed key has no known end.

**A server that wants a new sign-in** (#29, `report_sign_in_by`) names a date in the
`X-WhisperNib-Sign-In-By` header of a transcription; the tray says so in the same words.

Messages are fixed sentences; the key is read for the one authenticated call and is never logged,
put in a message or kept.
"""
import collections
import datetime
import logging
import math
import threading
import time

import httpx

from whisperwriter import app_sign_in
from whisperwriter import bounded_http
from whisperwriter import credentials
from whisperwriter import server_version
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

_log = logging.getLogger(__name__)

TITLE = 'WhisperNib'      # the product's name is not translated
EXPIRY_WARNING_DAYS = 7
RECHECK_INTERVAL_S = 60.0

INVALID_MESSAGE = QT_TRANSLATE_NOOP(
    'key_health',
    'The API key is no longer valid (revoked or expired). Open Settings › Model options '
    '(Recognition: API) and sign in again.')
EXPIRING_MESSAGE = QT_TRANSLATE_NOOP(
    'key_health',
    'The API key expires in {days} days ({date}). Open Settings › Model options (Recognition: '
    'API) and sign in again before then.')

# state: 'none' | 'expiring' | 'expired'; days: whole days left, rounded up (0 once expired)
Expiry = collections.namedtuple('Expiry', 'state days date')

_lock = threading.Lock()
_notifier = None
_inflight = set()
_last_check = {}
_monotonic = time.monotonic


def reset():
    """Forget the notifier and what is in flight (the tests' clean slate)."""
    global _notifier
    with _lock:
        _notifier = None
        _inflight.clear()
        _last_check.clear()


def set_notifier(notify):
    """Deliver the tray notices through notify(title, message); it may be called from any thread
    (the app passes a callable that hops to the GUI thread). None: nobody is told."""
    global _notifier
    with _lock:
        _notifier = notify


def notify(title, message):
    with _lock:
        target = _notifier
    if target is None:
        return
    try:
        target(title, message)
    except Exception as error:       # a notice that cannot be shown must not break a check
        _log.warning('a key notice could not be delivered (%s)', type(error).__name__)


# --- the end of an app key ------------------------------------------------------------------------

def _utc_now(now):
    return now if now is not None else datetime.datetime.now(datetime.timezone.utc)


def expiry(base_url, now=None):
    """The Expiry of the app key of `base_url`: 'none' for a hand-typed key, one with plenty of
    time left, or no account on record."""
    account = app_sign_in.account(base_url) if base_url else None
    if account is None or account.via != 'app':
        return Expiry('none', 0, '')
    ends = app_sign_in.parse_time(account.expires)
    if ends is None:
        return Expiry('none', 0, '')
    left = (ends - _utc_now(now)).total_seconds()
    date = app_sign_in.local_date(account.expires)
    if left <= 0:
        return Expiry('expired', 0, date)
    days = math.ceil(left / 86400)
    return Expiry('expiring' if days <= EXPIRY_WARNING_DAYS else 'none', days, date)


def remind_expiry(base_url, now=None):
    """Tell the tray that the app key of `base_url` expires soon (or has), at most once a local
    day. True when it was told."""
    if not base_url or server_version.is_openai(base_url):
        return False
    found = expiry(base_url, now)
    if found.state == 'none':
        return False
    today = _utc_now(now).astimezone().date().isoformat()
    if app_sign_in.reminded_on(base_url) == today:
        return False
    app_sign_in.set_reminded(base_url, today)
    if found.state == 'expired':
        message = translate('key_health', INVALID_MESSAGE)
    else:
        message = translate('key_health', EXPIRING_MESSAGE).format(days=found.days, date=found.date)
    notify(TITLE, message)
    return True


def report_sign_in_by(base_url, value, now=None):
    """transcription's hook for the `X-WhisperNib-Sign-In-By` header of a reply (#29): the server
    stops accepting this key then unless its owner signs in again (it checks regularly that they
    still belong to its group). Told like an expiry, at most once a local day, for a hand-typed
    key too. True when it was told. Never raises: the dictation has succeeded."""
    try:
        ends = app_sign_in.parse_time(value) if isinstance(value, str) else None
        if ends is None or not base_url or server_version.is_openai(base_url):
            return False
        left = (ends - _utc_now(now)).total_seconds()
        today = _utc_now(now).astimezone().date().isoformat()
        if left <= 0 or app_sign_in.reminded_on(base_url) == today:
            return False
        app_sign_in.set_reminded(base_url, today)
        notify(TITLE, translate('key_health', EXPIRING_MESSAGE).format(
            days=math.ceil(left / 86400), date=app_sign_in.local_date(value)))
        return True
    except Exception as error:       # a reminder that fails is a reminder that did not happen
        _log.warning('the sign-in reminder failed (%s)', type(error).__name__)
        return False


# --- a key the server refuses ---------------------------------------------------------------------

def check_unauthorized(base_url, http=None):
    """Decide whether the key of `base_url` is really refused (see the module docstring): a fresh
    /health, then one authenticated GET /models. True when the key was marked invalid (and the
    tray told); False for anything short of a second 401. Blocks: not for the dictation path."""
    if not base_url or server_version.is_openai(base_url) or app_sign_in.is_invalid(base_url):
        return False
    key = credentials.get(base_url)
    if not key:
        return False
    own = http is None
    http = http or app_sign_in.make_client(base_url)
    try:
        if server_version.probe(base_url, force=True, http=http) is None:
            return False                  # the server does not answer: nothing is known about the key
        reply = bounded_http.request(        # only the status counts
            http, 'GET', base_url.rstrip('/') + '/models', limit=0, whole_s=app_sign_in.HTTP_TIMEOUT_S,
            headers={'Authorization': f'Bearer {key}'})
    except (httpx.HTTPError, OSError, ValueError) as error:
        _log.info('the key check could not be made (%s)', type(error).__name__)
        return False
    finally:
        if own:
            http.close()
    if reply.status != 401:
        return False
    app_sign_in.mark_invalid(base_url)
    _log.info('the server refused the stored key: marked invalid')
    notify(TITLE, translate('key_health', INVALID_MESSAGE))
    return True


def report_unauthorized(base_url, source):
    """transcription's hook for a 401: start check_unauthorized on a daemon thread and return it,
    or None when nothing is to be checked (the environment's key, the OpenAI API, a check already
    running or made within RECHECK_INTERVAL_S). Never raises, never blocks."""
    if not base_url or source == 'env' or server_version.is_openai(base_url):
        return None
    origin = credentials.origin(base_url)
    now = _monotonic()
    with _lock:
        last = _last_check.get(origin)
        if origin in _inflight or (last is not None and now - last < RECHECK_INTERVAL_S):
            return None
        _inflight.add(origin)
        _last_check[origin] = now

    def run():
        try:
            check_unauthorized(base_url)
        except Exception as error:   # a check that fails is a check that did not happen
            _log.warning('the key check failed (%s)', type(error).__name__)
        finally:
            with _lock:
                _inflight.discard(origin)

    thread = threading.Thread(target=run, name='key-health', daemon=True)
    thread.start()
    return thread
