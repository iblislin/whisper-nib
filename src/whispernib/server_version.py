# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the app knows about the transcription server it is pointed at (#22, #19): its version and
its capabilities, read from `GET /health` (docs/api/openapi.yaml), and the one warning shown when
the server is older than this app (docs/api/compatibility.md).

The probe must never hold up a dictation, so it is a cache and a background thread:

* `prefetch(base_url)` starts the probe on a daemon thread (the app calls it when it starts, when
  the engine is rebuilt and when the API settings change) and returns at once;
* `capabilities(base_url)` only reads what a probe already found, so the dictation path sees
  either the server's capabilities or an empty set -- "unknown", which means the behaviour the
  app had before this module existed (post-processing done locally, no extension sent);
* `probe(base_url)` is the synchronous form (what the thread runs); nothing on the dictation
  path calls it.

A probe that worked is kept for the life of the process. A probe that failed is tried again
after RETRY_AFTER_S, so a server that was down at start-up is picked up later, but a dead URL
is not hammered once per dictation. The OpenAI API is never probed, and the request never
carries the API key (`/health` is public).
"""
import re
import threading
import time
from urllib.parse import urlsplit, urlunsplit

import httpx

from whispernib import bounded_http
from whispernib import local_http
from whispernib.i18n import QT_TRANSLATE_NOOP, translate

SUPPORTED = 'supported'
SERVER_OLDER = 'server_older'
UNKNOWN = 'unknown'
NOT_OURS = 'not_ours'        # answers /health, but is not a WhisperNib server (#129)

PROBE_TIMEOUT_S = 2.0       # for each step: the connection, the request, each piece of the answer
WHOLE_STEPS = 5             # and so many times that for the whole answer
MAX_HEALTH_BYTES = 65536
RETRY_AFTER_S = 60.0

TITLE = 'WhisperNib'      # the product's name is not translated
OLDER_SERVER = QT_TRANSLATE_NOOP(
    'server_version', 'The server is older than this app; please update the server.')

_VERSION = re.compile(r'^(?:win-)?v?(\d+)\.(\d+)\.(\d+)')
CAPABILITIES_SINCE = (0, 4, 0)      # the first server with GET /v1/capabilities

_lock = threading.Lock()
_cache = {}          # base_url -> (health dict or None, time it was recorded)
_inflight = set()    # base URLs a prefetch thread is working on
_then = {}           # base_url -> what the thread that asks it does next
_warned = set()      # base URLs the warning was already raised for
_pending = []        # warnings raised while no notifier was set
_notifier = None
_clock = time.monotonic


# ---------------------------------------------------------------------------------------------
# Classifying a server against this app
# ---------------------------------------------------------------------------------------------

def _parse(version):
    """(major, minor, patch) of '0.3.0', 'v0.3.0', 'win-v0.3.0-rc.2'; None when unreadable."""
    if not isinstance(version, str):
        return None
    found = _VERSION.match(version.strip())
    return tuple(int(part) for part in found.groups()) if found else None


def _series(version):
    """The part of a version that decides compatibility: (0, minor) while 0.x, (major,) from 1.0.

    A patch release only adds optional fields (compatibility.md), so it is never a mismatch.
    """
    return (0, version[1]) if version[0] == 0 else (version[0],)


def is_snapshot(health):
    """True for the answer of the snapshot server that predates version reporting
    (`{"status": "ok", "model": ..., "compute_type": ...}`, the first single-file server, deleted
    in #467 but maybe still running): the only server without a `version` that is recognisably a
    WhisperNib one."""
    return isinstance(health, dict) and 'version' not in health \
        and 'model' in health and 'compute_type' in health


def _is_ours(health):
    """True when `health` is the answer of a WhisperNib server, old or new: it reports a
    `version`, or it is the snapshot. Whatever else answers /health says nothing we may read."""
    return isinstance(health, dict) and ('version' in health or is_snapshot(health))


def answers_quickly(health):
    """True when `health` is a WhisperNib server's and promises that /health is answered quickly
    whatever the server does (`quick`, 0.4.1; #357). An older one of ours does not promise it."""
    return _is_ours(health) and health.get('quick') is True


def known_quick(base_url):
    """`answers_quickly` of what an earlier probe found, from the cache only; None when nothing
    usable came back or nobody asked."""
    with _lock:
        health = _cache.get(base_url, (None, 0))[0]
    return None if health is None else answers_quickly(health)


def classify(app_version, health):
    """'supported', 'server_older', 'not_ours' or 'unknown' for the server whose /health is `health`.

    A `health` without a `version` is the snapshot server, older than any version-reporting app,
    only when it is recognisably that server (it reports `model` and `compute_type`: is_snapshot).
    Any other answer without a version, such as whisper.cpp's own `{"status": "ok"}` (#129), is
    not a WhisperNib server: 'not_ours', never a warning, and nothing about it is read as "older"
    (`capabilities` of it stay empty). `health` None (unreachable, not JSON) and a dev build of
    the app are 'unknown': never a warning.
    """
    if not isinstance(health, dict):
        return UNKNOWN
    app = _parse(app_version)
    if app is None:
        return UNKNOWN
    if 'version' not in health:
        return SERVER_OLDER if is_snapshot(health) else NOT_OURS
    server = _parse(health['version'])
    if server is None:
        return UNKNOWN
    return SERVER_OLDER if _series(server) < _series(app) else SUPPORTED


# ---------------------------------------------------------------------------------------------
# Reading /health
# ---------------------------------------------------------------------------------------------

OPENAI_HOST = 'api.openai.com'


def is_openai(base_url):
    """True for the OpenAI API itself: no URL (which means it), or an https URL whose host, as
    parsed, is api.openai.com (any case, the default port).

    This decides where `OPENAI_API_KEY` of the environment may be sent (#132), so it is strict
    instead of a substring test: `https://api.openai.com.evil.example/`,
    `https://api.openai.com@evil.example/`, `https://evil.example/api.openai.com/v1` and plain
    `http://api.openai.com/v1` (the key would cross the network in the clear) are not OpenAI.
    A user-info part, a backslash, a space or any control character in the URL is refused too:
    the parsers of urllib and httpx read those differently, and the key must go where this
    function says. Anything it refuses is simply "a server of one's own": its own stored key,
    or none."""
    if not base_url:
        return True
    if not isinstance(base_url, str) or any(c.isspace() or c == '\\' or ord(c) < 32
                                            for c in base_url):
        return False
    try:
        parts = urlsplit(base_url)
        return (parts.scheme == 'https' and parts.hostname == OPENAI_HOST
                and parts.port in (None, 443) and '@' not in parts.netloc)
    except ValueError:                  # an unbalanced bracket, a port that is not a number
        return False


def health_url(base_url):
    """The /health URL of a server whose API base URL is `base_url` (the /v1 is dropped).

    Credentials in the URL are dropped too: the request carries nothing that identifies the user.
    """
    parts = urlsplit(base_url.strip())
    path = parts.path.rstrip('/')
    if path.endswith('/v1'):
        path = path[:-3]
    netloc = parts.netloc.rpartition('@')[2]
    return urlunsplit((parts.scheme, netloc, path + '/health', '', ''))


def health_from_reply(reply):
    """The health object of a bounded_http.Reply, or None (not 200, refused, not JSON, not an object)."""
    health = reply.json()
    return health if isinstance(health, dict) else None


def _fetch(url, timeout_s, http=None):
    """GET `url` without credentials; the health object or None. Never raises. `http` is an
    httpx.Client to ask through (key_health's, so one transport serves both of its requests)."""
    try:
        if http is None:      # #157: no proxy for this computer
            with httpx.Client(trust_env=local_http.trust_env(url)) as own:
                return _fetch(url, timeout_s, own)
        reply = bounded_http.request(http, 'GET', url, timeout=timeout_s, limit=MAX_HEALTH_BYTES,
                                     whole_s=WHOLE_STEPS * timeout_s)
    except (httpx.HTTPError, OSError, ValueError):
        return None
    return health_from_reply(reply)


def app_version():
    """This build's version (build-info.json, or git for a source tree); None when unknown.
    May run git, so only the probe thread calls it."""
    try:
        from whispernib import app_info
        return app_info.current_build().get('version') or None
    except Exception:        # a missing build-info or git is not a reason to fail a probe
        return None


# ---------------------------------------------------------------------------------------------
# The cache and the warning
# ---------------------------------------------------------------------------------------------

def set_notifier(notify):
    """Deliver the warning through notify(title, message), pending ones first. The app passes a
    callable that hops to the GUI thread; the probe thread calls it."""
    global _notifier
    with _lock:
        _notifier = notify
        pending, _pending[:] = list(_pending), []
    for title, message in pending:
        _deliver(notify, title, message)


def _deliver(notify, title, message):
    try:
        notify(title, message)
    except Exception:        # a notice that cannot be shown must not break a probe
        pass


def _warn_once(base_url):
    with _lock:
        if base_url in _warned:
            return
        _warned.add(base_url)
        notify = _notifier
        message = translate('server_version', OLDER_SERVER)
        if notify is None:
            _pending.append((TITLE, message))
            return
    _deliver(notify, TITLE, message)


def record(base_url, health):
    """Remember what /health said (None: nothing usable) and warn when the server is older."""
    with _lock:
        _cache[base_url] = (health, _clock())
    if classify(app_version(), health) == SERVER_OLDER:
        _warn_once(base_url)


def _fresh(base_url):
    """(known, health): known is False when there is no entry or a failed one has aged out."""
    entry = _cache.get(base_url)
    if entry is None:
        return False, None
    health, when = entry
    if health is None and _clock() - when >= RETRY_AFTER_S:
        return False, None
    return True, health


def probe(base_url, timeout_s=PROBE_TIMEOUT_S, force=False, http=None):
    """GET /health of the server at `base_url`, cached; the health dict or None (unreachable,
    or the OpenAI API). Blocks for up to `timeout_s`: never call it on the dictation path.
    `force` asks the server again whatever the cache holds (key_health: is the server really
    answering, now?) and replaces the cache entry; `http` is the httpx.Client to ask through."""
    if is_openai(base_url):
        return None
    if not force:
        with _lock:
            known, health = _fresh(base_url)
        if known:
            return health
    health = (_fetch(health_url(base_url), timeout_s) if http is None
              else _fetch(health_url(base_url), timeout_s, http))
    record(base_url, health)
    return health


def capabilities(base_url):
    """The capabilities the server reported, read from the cache only: an empty set when the
    server is unknown, unreachable, a snapshot without the list, or the OpenAI API."""
    if is_openai(base_url):
        return frozenset()
    with _lock:
        known, health = _fresh(base_url)
    listed = health.get('capabilities') if known and _is_ours(health) else None
    if not isinstance(listed, list):
        return frozenset()
    return frozenset(item for item in listed if isinstance(item, str))


def accounts(base_url):
    """The account service the server advertised (#48), from the cache only (never probes):
    {'url': str, 'app_sign_in': bool}, or None when the server is unknown, unreachable, the OpenAI
    API, says nothing about accounts, or sends something that is not that shape. Only those two
    keys are passed on."""
    if is_openai(base_url):
        return None
    with _lock:
        known, health = _fresh(base_url)
    advert = health.get('accounts') if known and _is_ours(health) else None
    if not isinstance(advert, dict):
        return None
    url, enabled = advert.get('url'), advert.get('app_sign_in')
    if not isinstance(url, str) or not url.strip() or not isinstance(enabled, bool):
        return None
    return {'url': url.strip(), 'app_sign_in': enabled}


def in_flight(base_url):
    with _lock:
        return base_url in _inflight


def health_with_capabilities(base_url):
    """The /health of a WhisperNib server that has `GET /v1/capabilities` (0.4.0 on), from the cache
    only; else None."""
    if is_openai(base_url):
        return None
    with _lock:
        known, health = _fresh(base_url)
    version = _parse(health.get('version')) if known and _is_ours(health) else None
    return health if version is not None and version >= CAPABILITIES_SINCE else None


def prefetch(base_url, then=None):
    """Start probing `base_url` on a daemon thread unless it is known, being probed already, or
    the OpenAI API. Returns at once.

    `then(base_url)` runs on such a thread once /health is known or has failed, after `in_flight` says
    that the probe is over (server_details asks the next question there). Several wait as one."""
    if is_openai(base_url):
        return
    with _lock:
        if then is not None:
            _then[base_url] = then
        if base_url in _inflight:
            return                  # that thread runs `then`
        known = _fresh(base_url)[0]
        if known and then is None:
            return
        if not known:
            _inflight.add(base_url)

    def run():
        try:
            if not known:
                probe(base_url)
        finally:
            with _lock:
                if not known:
                    _inflight.discard(base_url)
                later = _then.pop(base_url, None)
        if later is not None:
            later(base_url)

    threading.Thread(target=run, name='server-health', daemon=True).start()


def reset():
    """Forget everything, notifier included (the tests' clean slate)."""
    global _notifier
    with _lock:
        _cache.clear()
        _inflight.clear()
        _then.clear()
        _warned.clear()
        _pending.clear()
        _notifier = None
