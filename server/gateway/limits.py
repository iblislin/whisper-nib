# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's limits (server plan Task 12; #20): what keeps one client, or one burst, from
starving the decoder.

    DecodeQueue    at most `max_concurrent` decodes run at once (one per GPU); up to `queue_max`
                   further requests wait, each for at most `queue_timeout_s`; anything beyond
                   that is refused at once. Both refusals raise QueueFull, which the endpoint
                   answers with 503 + Retry-After: a client is told to come back, never left to
                   time out on a connection nobody will serve.
    Caller         watches the client while its request waits and is decoded: when it hangs up, the
                   request leaves the queue (#357).
    RateLimiter    a token bucket per key: a burst of `per_minute` requests, refilled evenly.
    Quota          audio seconds per key per UTC day, reset at 00:00 UTC. A request is charged
                   when it is admitted and refunded if it never produced a transcript.
    audio_seconds  the duration the quota charges for an upload.
    capped_receive an ASGI `receive` that stops a request body at a byte limit while it streams
                   in, so an oversized upload is refused without being read to the end.

State is in memory and per process: a restart resets the rate buckets and the daily quota. The
durable usage record is Task 13's accounting. Keys are Principals' `limit_key`: the key id for a
stored key, 'file' for every key of the static key file (they cannot be told apart) and 'open'
for a server run with ALLOW_NO_AUTH=1, so each of those shares one bucket.

PRIVACY: nothing here sees or logs anything but counts, sizes and durations.
"""
import asyncio
import math
import struct
import time

__all__ = ['BodyTooLarge', 'Caller', 'ClientGone', 'DecodeQueue', 'QueueFull', 'Quota', 'RateLimiter',
           'audio_seconds', 'capped_receive', 'limit_key']

DAY_S = 86400
# Bytes per second of the audio the app records (16 kHz, 16-bit, mono). Used to price an upload
# that is not a WAV the header of which we can read.
WAV_BYTES_PER_SECOND = 32000


class QueueFull(Exception):
    """No decode slot and no room (or no time) to wait. `reason` is 'full' (the wait queue is at
    queue_max) or 'timeout' (a waiter was not admitted within queue_timeout_s)."""

    def __init__(self, retry_after_s, reason):
        super().__init__(reason)
        self.retry_after_s = retry_after_s
        self.reason = reason


class DecodeQueue:
    """An async context manager around one decode: `async with queue: ...`.

    Admitted in arrival order. A waiter that times out or is cancelled leaves the queue without
    taking a slot. The queue does not know the client: `Caller` around it cancels a waiter whose
    client hung up. A slot is free when the block ends, so the block must last as long as the
    decode really runs. `on_wait`, when set, is called (in the event loop)
    each time a request starts waiting: tests use it to know a waiter is parked.
    """

    def __init__(self, max_concurrent=1, queue_max=8, queue_timeout_s=60.0, retry_after_s=5):
        if max_concurrent < 1:
            raise ValueError('max_concurrent must be at least 1')
        if queue_max < 0:
            raise ValueError('queue_max must not be negative')
        if queue_timeout_s < 0:
            raise ValueError('queue_timeout_s must not be negative')
        self.max_concurrent = max_concurrent
        self.queue_max = queue_max
        self.queue_timeout_s = queue_timeout_s
        self.retry_after_s = retry_after_s
        self.on_wait = None
        self._slots = asyncio.Semaphore(max_concurrent)
        self._running = 0
        self._waiting = 0

    @property
    def running(self):
        return self._running

    @property
    def waiting(self):
        return self._waiting

    @property
    def must_wait(self):
        """Whether entering now would wait (or be refused): every decode slot is taken."""
        return self._slots.locked()

    async def __aenter__(self):
        if self._slots.locked():
            if self._waiting >= self.queue_max:
                raise QueueFull(self.retry_after_s, 'full')
            self._waiting += 1
            try:
                if self.on_wait is not None:
                    self.on_wait()
                try:
                    async with asyncio.timeout(self.queue_timeout_s):
                        await self._slots.acquire()
                except TimeoutError:
                    raise QueueFull(self.retry_after_s, 'timeout') from None
            finally:
                self._waiting -= 1
        else:
            await self._slots.acquire()     # a free slot: this does not suspend
        self._running += 1
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self._running -= 1
        self._slots.release()


class ClientGone(Exception):
    """The client hung up before its answer."""


class Caller:
    """The client of a request whose body has been read, watched for as long as the block lasts:

        async with Caller(request.receive) as caller:
            async with queue:
                caller.hold()       # only when what follows cannot be stopped
                ...

    When the client hangs up, the block is cancelled where it stands (what it holds is given back on
    the way out) and ClientGone is raised, the way asyncio.timeout() raises TimeoutError. After
    `hold()` the block goes on to its end instead, and only `gone` says that nobody listens.
    A cancellation from outside stays a cancellation. `receive` is the ASGI one: after the body, the
    only thing it can bring is `http.disconnect`."""

    def __init__(self, receive):
        self.gone = False
        self._receive = receive
        self._cancels = False           # a hang-up cancels the block
        self._cancelled = False         # ... and has done so

    def hold(self):
        self._cancels = False

    async def _listen(self):
        while (await self._receive())['type'] != 'http.disconnect':
            pass
        self.gone = True
        if self._cancels:
            self._cancelled = True
            self._task.cancel()

    async def __aenter__(self):
        self._task = asyncio.current_task()
        self._before = self._task.cancelling()
        self._watch = asyncio.create_task(self._listen())
        try:
            await asyncio.sleep(0)      # the watch looks once: is the client gone already?
        except BaseException:
            self._watch.cancel()
            raise
        if self.gone:
            raise ClientGone()
        self._cancels = True
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self._cancels = False
        self._watch.cancel()
        if (self._cancelled and self._task.uncancel() <= self._before
                and exc_type is asyncio.CancelledError):
            raise ClientGone() from None


class RateLimiter:
    """A token bucket per key: `per_minute` tokens at most, refilled at per_minute/60 a second,
    one token per request. `acquire` returns 0.0 when admitted, else the seconds until a token
    exists. A refused request changes nothing, so hammering a limited key does not lengthen its
    wait. `clock` is monotonic seconds."""

    def __init__(self, per_minute, clock=time.monotonic):
        if per_minute <= 0:
            raise ValueError('per_minute must be positive')
        self._per_minute = per_minute
        self._clock = clock
        self._buckets = {}      # key -> (tokens, time of that count)

    def acquire(self, key):
        now = self._clock()
        tokens, then = self._buckets.get(key, (float(self._per_minute), now))
        tokens = min(float(self._per_minute), tokens + (now - then) * self._per_minute / 60.0)
        if tokens >= 1.0:
            self._buckets[key] = (tokens - 1.0, now)
            return 0.0
        return (1.0 - tokens) * 60.0 / self._per_minute


class Quota:
    """Audio seconds per key per UTC day. `reserve` admits a request whose audio fits in what is
    left of today (returns 0.0) or returns the seconds until 00:00 UTC. A clip longer than the
    whole daily allowance therefore never fits. `clock` is wall-clock seconds (time.time)."""

    def __init__(self, audio_seconds_per_day, clock=time.time):
        if audio_seconds_per_day <= 0:
            raise ValueError('audio_seconds_per_day must be positive')
        self._limit = audio_seconds_per_day
        self._clock = clock
        self._used = {}         # key -> (day number, seconds used that day)

    @staticmethod
    def day_of(now):
        return int(now // DAY_S)

    def today(self):
        return self.day_of(self._clock())

    def reserve(self, key, seconds):
        now = self._clock()
        day = self.day_of(now)
        used_day, used = self._used.get(key, (day, 0.0))
        if used_day != day:
            used = 0.0
        if used + seconds > self._limit:
            return (day + 1) * DAY_S - now
        self._used[key] = (day, used + seconds)
        return 0.0

    def refund(self, key, seconds, day=None):
        """Give back `seconds` reserved on `day` (default: today). A refund for a day that has
        ended is dropped: that day's count is gone."""
        day = self.today() if day is None else day
        used_day, used = self._used.get(key, (day, 0.0))
        if used_day == day:
            self._used[key] = (day, max(0.0, used - seconds))


_PCM, _FLOAT, _EXTENSIBLE = 1, 3, 0xFFFE
_SAMPLE_RATES = range(8000, 192001)
_CHANNELS = range(1, 9)
_BITS = (8, 16, 24, 32)
# The tail of the SubFormat GUID that WAVE_FORMAT_EXTENSIBLE uses for a plain format code: the
# GUID is {<code>-0000-0010-8000-00aa00389b71}, the code being its first four bytes.
_GUID_TAIL = bytes.fromhex('00001000800000aa00389b71')


def _format_code(audio, body, size):
    """The format code of the fmt chunk at `body` (`size` bytes): its own tag, or for
    WAVE_FORMAT_EXTENSIBLE the code inside the SubFormat GUID. None when an extensible header is
    malformed (cbSize under 22, a chunk too short to hold the GUID, a GUID that is not a plain
    format code)."""
    tag = int.from_bytes(audio[body:body + 2], 'little')
    if tag != _EXTENSIBLE:
        return tag
    if size < 40 or body + 40 > len(audio):
        return None
    if int.from_bytes(audio[body + 16:body + 18], 'little') < 22:      # cbSize
        return None
    guid = audio[body + 24:body + 40]
    if guid[4:] != _GUID_TAIL:
        return None
    return int.from_bytes(guid[:4], 'little')


def _wav_seconds(audio):
    """The seconds of audio a RIFF/WAVE upload holds by its own format, or None when it is not
    a WAV whose format is plain and plausible (the caller then prices it by size).

    The header is the client's, and the decoder may read it differently from a parser that is
    too forgiving, so this is deliberately strict:
    - the byte rate it states is never read: the rate is derived from the sample rate, channel
      count and sample width, which are validated first;
    - the data chunk's declared size is never trusted (a client can declare 1, or 0xFFFFFFFF):
      every byte after the data chunk's header counts as samples;
    - a second fmt chunk makes the file unparseable here (ffmpeg uses the first; which one a
      given decoder honours is not something to price on);
    - WAVE_FORMAT_EXTENSIBLE counts only with cbSize >= 22 and a PCM or IEEE-float SubFormat."""
    if len(audio) < 12 or audio[:4] != b'RIFF' or audio[8:12] != b'WAVE':
        return None
    byte_rate = 0
    seen_fmt = False
    pos = 12
    while pos + 8 <= len(audio):
        chunk, size = audio[pos:pos + 4], int.from_bytes(audio[pos + 4:pos + 8], 'little')
        body = pos + 8
        if chunk == b'fmt ':
            if seen_fmt:
                return None
            seen_fmt = True
            if size >= 16 and body + 16 <= len(audio):
                code = _format_code(audio, body, size)
                _tag, channels, rate, _stated_rate, _align, bits = struct.unpack_from(
                    '<HHIIHH', audio, body)
                plausible = (code in (_PCM, _FLOAT) and channels in _CHANNELS
                             and rate in _SAMPLE_RATES and bits in _BITS
                             and (code != _FLOAT or bits == 32))
                byte_rate = rate * channels * bits // 8 if plausible else 0
        elif chunk == b'data':
            if byte_rate <= 0:
                return None
            return (len(audio) - body) / byte_rate
        pos = body + size + (size & 1)
    return None


def audio_seconds(audio):
    """What the daily quota charges an upload: its size over 32000 bytes a second (the app's
    16 kHz 16-bit mono), or, for a WAV whose format is plain and plausible (see _wav_seconds),
    the longer of that and the duration the format gives. So no header can make audio cheaper
    than its size implies; a denser format (stereo, 44.1 kHz, 24-bit) costs more than it lasts,
    a slower one (8 kHz, 8-bit) costs what it lasts.

    The upstreams decode any format ffmpeg reads, so a non-WAV upload is not refused; but a
    compressed one lasts longer than the size estimate says (an MP3 at 128 kbit/s is priced at
    half its length). Documented in server/README.md ("Gateway limits")."""
    by_size = len(audio) / WAV_BYTES_PER_SECOND
    seconds = _wav_seconds(audio)
    return by_size if seconds is None else max(seconds, by_size)


def limit_key(principal):
    """The key the rate limiter and the quota count a Principal under (see the module doc)."""
    return principal.key_id if principal.key_id is not None else principal.source


def retry_after_header(seconds):
    """A Retry-After value: whole seconds, at least 1, rounded up."""
    return str(max(1, math.ceil(seconds)))


class BodyTooLarge(Exception):
    """A request body passed the byte limit while it was being read."""


def capped_receive(receive, max_bytes):
    """An ASGI `receive` that raises BodyTooLarge as soon as more than `max_bytes` of request
    body have arrived, instead of after the whole body has been spooled."""
    seen = 0

    async def capped():
        nonlocal seen
        message = await receive()
        if message['type'] == 'http.request':
            seen += len(message.get('body', b''))
            if seen > max_bytes:
                raise BodyTooLarge()
        return message
    return capped
