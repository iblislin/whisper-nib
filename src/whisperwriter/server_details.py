# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the configured server says about its models (#383): `GET /v1/capabilities`, asked in the background and
kept, as server_version does it with /health.

* `prefetch(base_url)` starts it (the app calls it at the start, when the engine is rebuilt and when settings
  are applied) and returns at once. /health is asked first; only a WhisperNib server from 0.4.0 on is asked
  further, and the OpenAI API never.
* `details(base_url, model)` reads what is kept and never waits. Whatever went wrong, nothing is said about
  the model (model_details.unknown), and the program does what it did before it could ask.

THE KEY. This route needs it, /health does not. It is the one stored for the address (credentials), it goes to
that address only, no redirect is followed, and OpenAI's host is refused however the address is written. A fault
is logged by the name of its class alone: the text of an exception, or of an answer, may repeat the key. An
answer that holds the key is thrown away.

An answer is kept for the address and the key that got it, for the life of the process. A refusal or a missing
route (4xx) is an answer too; any other fault is asked again at the next `prefetch` after RETRY_AFTER_S.
"""
import hashlib
import json
import logging
import re
import threading
import time
from typing import NamedTuple, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

from whisperwriter import app_sign_in
from whisperwriter import credentials
from whisperwriter import model_details
from whisperwriter import server_version

_log = logging.getLogger(__name__)

RETRY_AFTER_S = 60.0
WHOLE_S = 15.0          # the whole answer; the client's own limits are for each step
LARGEST = 1_000_000     # bytes of an answer
_SENDABLE = re.compile(r'[!-~]+')       # visible ASCII

_clock = time.monotonic


class _Kept(NamedTuple):
    key: Optional[str]      # the digest of the key it was asked with; None: without one
    body: Optional[dict]    # {'model_details': ...}; None: nothing that can be read
    again_at: Optional[float] = None    # when a fault may be asked again; None: never


_lock = threading.Lock()
_kept = {}              # base_url -> _Kept
_asking = set()         # base URLs being asked now


def _digest(key):
    return hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest() if key else None


def _answered(base_url, digest):
    """Whether nothing is to be asked with this key now. Call it with the lock."""
    kept = _kept.get(base_url)
    return (kept is not None and kept.key == digest
            and (kept.again_at is None or _clock() < kept.again_at))


def _key_now(base_url):
    """The digest of the key in the credential cache, without waiting for the store."""
    cached = credentials.peek(base_url)
    return _digest(cached[0]) if cached else None


def capabilities_url(base_url):
    """The httpx.URL to ask, or None when the key must not go there. A user name, a password, a query
    and a fragment in the address are dropped."""
    parts = urlsplit(base_url.strip())
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        return None
    url = httpx.URL(urlunsplit((parts.scheme, parts.netloc.rpartition('@')[2],
                                parts.path.rstrip('/') + '/capabilities', '', '')))
    if url.host.lower().rstrip('.') == server_version.OPENAI_HOST:
        return None
    # the key was looked up by urllib's reading of the address; httpx has to read the same host
    # ('example。com' is another one to urllib and example.com to httpx)
    return url if url.host == parts.hostname.lower() else None


def _fetch(url, key):
    """(status, the parsed body or None) of one request. Raises what httpx and json raise.

    The answer is asked for unpacked and read as it came. A packed one is refused: httpx unpacks it a
    whole piece at a time, so a few kB could fill the memory before LARGEST is looked at."""
    headers = {'Accept-Encoding': 'identity'}
    if key:
        headers['Authorization'] = f'Bearer {key}'
    started, data = _clock(), bytearray()
    with app_sign_in.make_client(str(url)) as http:     # it follows no redirect
        with http.stream('GET', url, headers=headers) as response:
            if response.status_code != 200:
                return response.status_code, None
            if response.headers.get('content-encoding', 'identity').strip().lower() != 'identity':
                return 200, None
            for chunk in response.iter_raw():
                if len(data) + len(chunk) > LARGEST or _clock() - started > WHOLE_S:
                    return 200, None
                data += chunk
    return 200, json.loads(data)


def _ask(base_url):
    """On the thread of server_version.prefetch, after /health. Never raises: a traceback would show
    the exception's text."""
    try:
        if server_version.health_with_capabilities(base_url) is None:
            return
        url = capabilities_url(base_url)
        if url is None:
            return
        key = credentials.effective_key(base_url)[0]
        if key and not _SENDABLE.fullmatch(key):    # the library would log the header it refuses
            _log.info('the server was not asked about its models: the key cannot stand in a header')
            return
        digest = _digest(key)
        with _lock:
            if base_url in _asking or _answered(base_url, digest):
                return
            _asking.add(base_url)
    except Exception as error:      # noqa: BLE001 -- nothing is said, and no text of it is shown
        _log.info('the server was not asked about its models (%s)', type(error).__name__)
        return
    body, final = None, False
    try:
        status, answer = _fetch(url, key)
        final = 400 <= status < 500
        if isinstance(answer, dict):
            body = {'model_details': answer.get('model_details')}
            final = True
            if key and key in json.dumps(body, ensure_ascii=False):
                body = None
    except Exception as error:      # noqa: BLE001 -- the same
        body, final = None, False
        _log.info('the server did not say what its models can do (%s)', type(error).__name__)
    finally:
        with _lock:
            _asking.discard(base_url)
            _kept[base_url] = _Kept(digest, body, None if final else _clock() + RETRY_AFTER_S)


def prefetch(base_url):
    """Ask the server at `base_url` on a daemon thread: its /health unless that is known, then what
    its models can do, unless that is. Returns at once; nothing for the OpenAI API."""
    if server_version.is_openai(base_url):
        return
    with _lock:
        answered = _answered(base_url, _key_now(base_url))
    server_version.prefetch(base_url, then=None if answered else _ask)


def details(base_url, model):
    """The model_details.ModelDetails of `model`, the name in the settings, on the server at `base_url`,
    as far as it is known now. Never waits and never asks."""
    if server_version.is_openai(base_url):
        return model_details.openai(model)
    health = server_version.health_with_capabilities(base_url)
    with _lock:
        kept = _kept.get(base_url)
    if health is None or kept is None or kept.key != _key_now(base_url):
        return model_details.unknown(model)
    return model_details.from_answer(kept.body, model, health.get('model'))


def reset():
    """Forget everything (the tests' clean slate)."""
    with _lock:
        _kept.clear()
        _asking.clear()
