# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Is the server THERE while an API-mode dictation waits for its text? (#357)

Two seconds decide whether a server answers at all, not how long it may decode:

* connecting takes at most CONNECT_S for EACH address of the name, and at most ADDRESSES times that
  in all, the name lookup and TLS included. A name can have an IPv6 address that is dead and an
  IPv4 address that lives. socket.create_connection, which httpcore calls, tries them one after the
  other and gives each the whole limit, so the library does the first part; it has no limit for the
  lookup and none for the sum, so that clock is kept here. (Trying both addresses beside each other
  would save the 2 s, but httpx has no public way to do it: it would take a network backend of our
  own, with the user's proxies built anew on it.)
* while the answer is awaited, `GET /health` of the same server is asked beside it every
  PING_EVERY_S, over a connection of its own. It has PING_S for its answer, and to connect the same
  time as the request: with a dead first address each ping loses CONNECT_S there too. Two pings in
  a row without an answer end the wait at once. One lost ping is no failure.

Only a server that PROMISES a quick /health (`"quick": true`, our gateway from 0.4.1) is judged by its
pings. Another service, and an older gateway of ours, may be slow to answer while it decodes, and
then a healthy request would be cut; so app and server can be updated in any order. What a server
promises is found out once and kept for the life of the program: server_version may know it already,
else the first ping asks. A 404, a refusal, a redirect or any other answer means "no pings". A
first ping without any answer says nothing about the address: the next request asks again, one ping
each, and after UNKNOWN_PINGS of them there are no more. The OpenAI API is never pinged.

A ping carries no key, no cookie and nothing about the recording. It uses the proxy and the
certificates that the request uses (local_http.trust_env, #157).

`Watch.run(call)` runs the request on a thread and waits for it on the caller's, which is never the
GUI thread. When the wait is given up, the request's thread sees it at its next step (it reads in
pieces of SLICE_S), closes its connection and ends, so the server learns that nobody listens. A
name lookup cannot be interrupted: its thread ends when the lookup does, and sends nothing. No new
ping starts after the request has ended; one under way ends by its own limits.
"""
import threading
import time

import httpx

from whisperwriter import local_http
from whisperwriter import server_version

CONNECT_S = 2.0             # for one address of the server's name
ADDRESSES = 2               # so many are waited for
PING_S = 2.0
PING_EVERY_S = 3.0          # from the start of one ping to the start of the next, or its end
PINGS_LOST = 2              # in a row: the server is not there
UNKNOWN_PINGS = 3           # first pings without any answer, then no more to that server
SLICE_S = 0.25
MAX_HEALTH_BYTES = 65536
NO_CONNECTION = 'no connection in time'

QUICK, OTHER, BROKEN, SILENT = 'quick', 'other', 'broken', 'silent'

_lock = threading.Lock()
_quick = {}                 # base URL -> True (promises a quick /health) or False (no pings)
_unanswered = {}            # base URL -> first pings without any answer
_asking = set()             # base URLs whose first ping is under way


def reset():
    """Forget every server (the tests' clean slate)."""
    with _lock:
        _quick.clear()
        _unanswered.clear()
        _asking.clear()


def _known(base_url):
    """True: pings judge this server. False: it is never pinged. None: not found out yet."""
    if server_version.is_openai(base_url):
        return False
    with _lock:
        known = _quick.get(base_url)
    if known is None:
        known = server_version.known_quick(base_url)
    return known


def _claim_first(base_url):
    """True for the one request that may send the first ping now."""
    with _lock:
        if base_url in _asking:
            return False
        _asking.add(base_url)
        return True


def _remember(base_url, answer):
    with _lock:
        _asking.discard(base_url)
        if answer == SILENT:
            _unanswered[base_url] = _unanswered.get(base_url, 0) + 1
            if _unanswered[base_url] >= UNKNOWN_PINGS:
                _quick[base_url] = False
        else:
            _quick[base_url] = answer == QUICK


def _connect_limit():
    return ADDRESSES * CONNECT_S


def _ping_limit():
    """The most that one ping may take in all. A server that connects and says nothing is found
    out after PING_S, by the ping's own limit; this one is for a name that does not resolve."""
    return _connect_limit() + PING_S


def _ask(url):
    """One ping: QUICK, OTHER (somebody answers, but without that promise), BROKEN (a server error: a
    proxy whose server is gone answers 502) or SILENT (nobody). Never raises."""
    end = time.monotonic() + _ping_limit()
    try:
        with httpx.Client(timeout=httpx.Timeout(PING_S, connect=CONNECT_S), follow_redirects=False,
                          trust_env=local_http.trust_env(url)) as client, \
                client.stream('GET', url) as reply:
            if reply.status_code >= 500:
                return BROKEN
            if reply.status_code != 200:
                return OTHER
            body = b''
            for piece in reply.iter_bytes():
                body += piece
                if time.monotonic() > end:
                    return SILENT
                if len(body) > MAX_HEALTH_BYTES:
                    return OTHER
            whole = httpx.Response(200, content=body)
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
        return SILENT
    health = server_version.health_from_response(whole)
    return QUICK if server_version.answers_quickly(health) else OTHER


class _Ping:
    def __init__(self, first):
        self.first = first          # it finds out what the server is, and judges nothing
        self.started = time.monotonic()
        self.answer = None


class Watch:
    """The watch over one transcription request, its further tries included."""

    def __init__(self, base_url):
        self._base_url = base_url
        self._changed = threading.Condition()   # guards everything below
        self._request = None                    # of the try that runs
        self._connecting_since = None
        self._connect_took = 0.0                # the last one that failed
        self._awaiting = False                  # sent whole, no answer yet
        self._next_ping = 0.0
        self._ping = None
        self._asked = False                     # an unknown server, and it did not answer
        self._lost = 0
        self._gave_up = None                    # why, or None
        self._done = False

    # -- on the request's thread ---------------------------------------------------------------

    def prepare(self, request):
        """Before each try (the client's `_prepare_request`): follow this httpx request."""
        with self._changed:
            self._request = request
            self._connecting_since = None
            self._awaiting = False
        self.check()
        request.extensions = {**request.extensions, 'trace': self._trace}

    def no_answer(self, why):
        """The error of a server that is not there. openai's own class, so it is classified and
        worded like every other lost connection and the library does not try again."""
        from openai import APIConnectionError
        return APIConnectionError(message='The server does not answer: ' + why,
                                  request=self._request)

    def no_connection(self, error):
        """The error to raise instead of another try when `error` (httpx's) says that connecting
        took the whole time of an address; None for anything else. A refusal counts too when an
        address before it did not react: the socket module reports only the last one."""
        with self._changed:
            slow = self._connect_took >= CONNECT_S
        if isinstance(error, httpx.ConnectTimeout) or (
                isinstance(error, httpx.ConnectError) and slow):
            return self.no_answer(NO_CONNECTION)
        return None

    def check(self):
        """Raise when the wait was given up."""
        with self._changed:
            why = self._gave_up
        if why is not None:
            raise self.no_answer(why)

    def _trace(self, event, info):
        """httpx's `trace` extension: what the connection does, step by step."""
        name = event.partition('.')[2]
        request = info.get('request')
        if getattr(request, 'method', None) == b'CONNECT':
            return                  # the way through a proxy is still connecting
        with self._changed:
            told = True
            if name == 'connect_tcp.started':
                self._connecting_since = time.monotonic()
            elif name in ('connect_tcp.failed', 'start_tls.failed'):
                if self._connecting_since is not None:
                    self._connect_took = time.monotonic() - self._connecting_since
                self._connecting_since = None
            elif name == 'send_request_headers.started':
                self._connecting_since = None
            elif name == 'send_request_body.complete' and self._connecting_since is None:
                self._awaiting = True
                self._lost, self._ping = 0, None
                self._next_ping = time.monotonic() + PING_EVERY_S
            elif name in ('receive_response_headers.complete', 'receive_response_headers.failed'):
                self._awaiting = False
            else:
                told = False
            if told:
                self._changed.notify_all()
        if event.endswith(('connect_tcp.complete', 'start_tls.complete')):
            stream = info.get('return_value')
            try:
                self.check()
            except Exception:
                stream.close()
                raise
            self._read_in_slices(stream)
        elif name in ('connect_tcp.started', 'start_tls.started', 'send_request_headers.started',
                      'receive_response_headers.started'):
            self.check()            # never at `response_closed`: that is the hang-up itself

    def _read_in_slices(self, stream):
        """Let a read of `stream` (an httpcore NetworkStream) notice that the wait was given up."""
        import httpcore
        read = stream.read

        def sliced(max_bytes, timeout=None):
            end = None if timeout is None else time.monotonic() + timeout
            while True:
                self.check()
                left = SLICE_S if end is None else min(SLICE_S, end - time.monotonic())
                try:
                    return read(max_bytes, timeout=max(left, 0.001))
                except httpcore.ReadTimeout:
                    if end is not None and time.monotonic() >= end:
                        raise
        stream.read = sliced

    # -- on the caller's thread ----------------------------------------------------------------

    def run(self, call):
        """What `call()` returns or raises, or the error of a server that is not there."""
        outcome = {}

        def work():
            try:
                outcome['value'] = call()
            except BaseException as error:      # handed to the caller, whatever it is
                outcome['error'] = error
            with self._changed:
                self._done = True
                self._changed.notify_all()

        threading.Thread(target=work, name='api-request', daemon=True).start()
        try:
            with self._changed:
                while not self._done and self._gave_up is None:
                    self._changed.wait(self._step())
        except BaseException:
            with self._changed:
                self._gave_up = 'the wait was ended'
            raise
        if not self._done:
            raise self.no_answer(self._gave_up)
        if 'error' in outcome:
            raise outcome['error']
        return outcome['value']

    def _step(self):
        """Do what is due (the lock is held); the seconds until something is due again, None when
        nothing is, 0 when the wait has just been given up."""
        now = time.monotonic()
        if self._connecting_since is not None:
            left = self._connecting_since + _connect_limit() - now
            if left <= 0:
                self._gave_up = NO_CONNECTION
            return max(left, 0)
        if not self._awaiting:
            return None
        ping = self._ping
        if ping is not None:
            left = ping.started + _ping_limit() - now
            if ping.answer is None and left > 0:
                return left
            self._ping = None
            if ping.first:
                self._asked = True          # this request does not ask an unknown server twice
            else:
                self._lost = 0 if ping.answer in (QUICK, OTHER) else self._lost + 1
                if self._lost >= PINGS_LOST:
                    self._gave_up = f'{PINGS_LOST} health checks in a row got no reply'
                    return 0
        known = _known(self._base_url)
        if known is False or (known is None and self._asked):
            return None
        if now < self._next_ping:
            return self._next_ping - now
        self._next_ping = now + PING_EVERY_S
        if known is None and not _claim_first(self._base_url):
            return PING_EVERY_S             # another request is finding out
        self._ping = ping = _Ping(first=known is None)
        threading.Thread(target=self._run_ping, args=(ping,), name='api-ping', daemon=True).start()
        return _ping_limit()

    def _run_ping(self, ping):
        answer = _ask(server_version.health_url(self._base_url))
        # Remembered here, so that an answer counts also when the request has ended meanwhile.
        if ping.first or answer == OTHER:   # OTHER of a known one: another server lives there now
            _remember(self._base_url, answer)
        with self._changed:
            ping.answer = answer
            self._changed.notify_all()
