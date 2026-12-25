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
each, and after UNKNOWN_PINGS of them there are no more. A server error (5xx) says nothing either, a
proxy gives it while its server starts: one ping a request, without an end. The OpenAI API is never
pinged.

A server that answers its pings is ALIVE, however slow it is or however many others it serves first:
the caller's limit for an answer does not count then, and the recording is sent once. So:

* that wait ends FAR_S after the recording was sent (or after the recording's own length, when that
  is longer). The gateway gives its engine the same 5 minutes (REQUEST_TIMEOUT_S), and its /health
  goes on answering when the engine stands still, so without this end the wait would have none;
* the user is told once that it goes on (`Waits.on_long`) and can give it up with two presses of the
  hotkey (`Waits.press`). One press may mean "the next sentence" and never throws a text away;
* something between here and the server may have a limit of its own (nginx: 60 s without a byte). A
  504 after LATE_S is therefore final, and after a connection that is lost so late there is only one
  more try. Else the same wait would come again and again. A 503 is the server's own "come back":
  the gateway lets nobody queue longer than 60 s, and dropped the recording before it answered so.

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
FAR_S = 300.0               # the longest wait for a server that is alive; the gateway's own limit
LATE_S = 15.0               # a try that ends without a text after this was cut off, not refused
CUT_OFF_STATUS = (504, 524)     # a proxy's "the server took too long" (524: Cloudflare)
LOST_STATUS = (502, 520)        # a proxy that lost its own connection to the server
PRESS_AGAIN_S = 5.0         # a second press of the hotkey this soon after the first gives a long wait up
MAX_HEALTH_BYTES = 65536
NO_CONNECTION = 'no connection in time'

QUICK, OTHER, BROKEN, SILENT = 'quick', 'other', 'broken', 'silent'
ASKED, GIVEN_UP = 'asked', 'given up'       # what a press during a long wait did (Waits.press)

_lock = threading.Lock()
_quick = {}                 # base URL -> True (promises a quick /health) or False (no pings)
_unanswered = {}            # base URL -> first pings without any answer
_asking = set()             # base URLs whose first ping is under way


_bound = threading.local()  # .waits: the Waits of the recorder that runs on this thread


class WaitEnded(Exception):
    """The user ended the wait, or the program ends. Not a failure: nothing is reported."""


class Waits:
    """The requests of one recorder: what it needs to end their wait. `with waits:` binds it to the
    thread that calls transcribe(), as transcribe_progress.Progress; without one a Watch has no owner.
    `on_long()` is called on that thread, once, when a wait goes on past the usual limit."""

    def __init__(self, on_long=None):
        self.clock = time.monotonic     # of the presses; the tests' seam
        self._pressed_at = None         # the press that another one may confirm
        self._on_long = on_long
        self._lock = threading.Lock()
        self._watches = set()
        self._ended = False
        self._told = False

    def __enter__(self):
        _bound.waits = self
        return self

    def __exit__(self, *exc):
        _bound.waits = None

    def add(self, watch):
        with self._lock:
            self._watches.add(watch)
            ended = self._ended
        if ended:
            watch.end()

    def discard(self, watch):
        with self._lock:
            self._watches.discard(watch)

    def end(self):
        """End every wait, also of requests that are still to come. Any thread; returns at once."""
        with self._lock:
            self._ended = True
            watches = list(self._watches)
        for watch in watches:
            watch.end()

    def is_long(self):
        """Whether a request waits past the usual limit now."""
        with self._lock:
            return not self._ended and any(watch.is_long() for watch in self._watches)

    def press(self):
        """The hotkey was pressed. None: no request waits past the usual limit, and nothing was done.
        ASKED: the first press, nothing ends. GIVEN_UP: the second one within PRESS_AGAIN_S."""
        if not self.is_long():
            return None
        now = self.clock()
        with self._lock:
            confirmed = self._pressed_at is not None and now - self._pressed_at <= PRESS_AGAIN_S
            self._pressed_at = None if confirmed else now
        if not confirmed:
            return ASKED
        self.end()
        return GIVEN_UP

    def tell(self):
        with self._lock:
            told, self._told = self._told, True
        if not told and self._on_long is not None:
            self._on_long()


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
        elif answer != BROKEN:      # a server error is no answer: the next request asks again (#389)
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

    def __init__(self, base_url, audio_seconds=0):
        self._base_url = base_url
        self._far_s = max(FAR_S, audio_seconds)
        self._waits = getattr(_bound, 'waits', None)
        self._changed = threading.Condition()   # guards everything below
        self._request = None                    # of the try that runs
        self._connecting_since = None
        self._connect_took = 0.0                # the last one that failed
        self._awaiting = False                  # sent whole, no answer yet
        self._next_ping = 0.0
        self._ping = None
        self._asked = False                     # an unknown server, and it did not answer
        self._lost = 0
        self._sent_at = None                    # when the try that runs was sent whole
        self._first_sent_at = None              # when the first one was
        self._long = False                      # it waits past the caller's limit: the server is alive
        self._told = False
        self._lost_late = 0                     # connections lost after LATE_S
        self._gave_up = None                    # makes the error of a wait that was given up, or None
        self._done = False

    # -- on the request's thread ---------------------------------------------------------------

    def prepare(self, request):
        """Before each try (the client's `_prepare_request`): follow this httpx request."""
        with self._changed:
            self._request = request
            self._connecting_since = None
            self._awaiting = False
            self._sent_at = None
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

    def too_late(self, response):
        """The error to raise instead of another try when this one was cut off after a long wait: by
        the proxy's `response`, or (None) by a lost connection. None: try again as ever."""
        with self._changed:
            waited = 0 if self._sent_at is None else time.monotonic() - self._sent_at
            if waited < LATE_S or _known(self._base_url) is not True:
                return None
            if response is None:
                why = 'the connection was lost'
            elif response.status_code in CUT_OFF_STATUS + LOST_STATUS or (
                    # The one more try waited in the queue behind the decode of the lost one.
                    response.status_code == 503 and self._lost_late):
                why = f'HTTP {response.status_code}'
            else:
                return None
            if response is None or response.status_code in LOST_STATUS:
                self._lost_late += 1
                if self._lost_late < 2:
                    return None
        return self._marked('server_cut_off', f'The request was cut off after {waited:.0f} s ({why}), '
                                              'while the server was still answering its health checks')

    def _marked(self, mark, message):
        """An error of openai's class that error_log words by its mark."""
        from openai import APIConnectionError
        error = APIConnectionError(message=message, request=self._request)
        setattr(error, mark, True)
        return error

    def _far_end(self):
        return self._marked('server_too_slow', f'No text after {self._far_s:.0f} s, while the server '
                                               'was still answering its health checks')

    def check(self):
        """Raise when the wait was given up."""
        with self._changed:
            error = self._gave_up
        if error is not None:
            raise error()

    def _outlasts(self):
        """Whether to wait on although the caller's limit has passed: the server is alive. (Two lost
        pings and the far end give the wait up elsewhere.)"""
        with self._changed:
            if not self._awaiting or _known(self._base_url) is not True:
                return False
            if not self._long:
                self._long = True
                self._changed.notify_all()
            return True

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
                self._sent_at = time.monotonic()
                self._first_sent_at = self._first_sent_at or self._sent_at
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
        """Let a read of `stream` (an httpcore NetworkStream) notice that the wait was given up, and go
        on past its limit while the server is alive."""
        import httpcore
        read = stream.read

        def sliced(max_bytes, timeout=None):
            end = None if timeout is None else time.monotonic() + timeout
            while True:
                self.check()
                left = SLICE_S if end is None else min(SLICE_S, end - time.monotonic())
                try:
                    return read(max_bytes, timeout=left if left > 0 else SLICE_S)
                except httpcore.ReadTimeout:
                    if end is not None and time.monotonic() >= end and not self._outlasts():
                        raise
        stream.read = sliced

    # -- on the caller's thread ----------------------------------------------------------------

    def end(self):
        """Give the wait up: `run` raises WaitEnded. Any thread."""
        with self._changed:
            if self._gave_up is None:
                self._gave_up = lambda: WaitEnded('the wait for the server was ended')
            self._changed.notify_all()

    def is_long(self):
        with self._changed:
            return self._long and not self._done and self._gave_up is None

    def was_long(self):
        with self._changed:
            return self._long

    def run(self, call):
        """What `call()` returns or raises, or the error of a wait that was given up."""
        if self._waits is not None:
            self._waits.add(self)
        try:
            return self._run(call)
        finally:
            if self._waits is not None:
                self._waits.discard(self)

    def _run(self, call):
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
            while True:
                with self._changed:
                    if self._done or self._gave_up is not None:
                        break
                    tell = self._long and not self._told
                    if not tell:
                        self._changed.wait(self._step())
                    self._told = self._told or tell
                if tell and self._waits is not None:
                    self._waits.tell()
        except BaseException:
            self.end()
            raise
        if not self._done:
            raise self._gave_up()
        if 'error' in outcome:
            raise outcome['error']
        return outcome['value']

    def _step(self):
        """Do what is due (the lock is held); the seconds until something is due again, None when
        nothing is, 0 when the wait has just been given up."""
        now = time.monotonic()
        due = self._watch_server(now)
        if self._gave_up is not None or self._first_sent_at is None \
                or _known(self._base_url) is not True:
            return due
        left = self._first_sent_at + self._far_s - now      # its further tries are inside
        if left <= 0:
            self._gave_up = self._far_end
            return 0
        return left if due is None else min(due, left)

    def _give_up(self, why):
        self._gave_up = lambda: self.no_answer(why)

    def _watch_server(self, now):
        """_step's part that asks whether the server is there."""
        if self._connecting_since is not None:
            left = self._connecting_since + _connect_limit() - now
            if left <= 0:
                self._give_up(NO_CONNECTION)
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
                    self._give_up(f'{PINGS_LOST} health checks in a row got no reply')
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
