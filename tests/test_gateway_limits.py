# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's limits (server/gateway/limits.py, server plan Task 12; #20): at most
`max_concurrent` decodes at a time, a bounded wait queue that answers 503 + Retry-After instead of
timing out, a per-key rate limit (token bucket) and a per-key daily audio quota (429 +
Retry-After), and an upload cap that is enforced while the body streams in.

Determinism: nothing here sleeps to order events. Concurrent requests are sequenced with
threading/asyncio events (the fake backend's `started`/`gate`, the queue's `on_wait` hook),
every wait has a bounded timeout, and the rate limiter and the quota run on an injected clock.
The only real-time delay is the queue-timeout test's tens of milliseconds, whose outcome (a
waiter that is never admitted must time out) does not depend on timing.

The gateway's dependencies live in server/requirements-dev.txt, not in the app's venv; without
them this module skips at class level (a module-level SkipTest would crash
tools/run_tests_parallel.py). CI's gateway-unit job sets REQUIRE_GATEWAY_DEPS=1.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_gateway_limits -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import asyncio
import io
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MISSING = None
try:
    import fastapi  # noqa: F401
    import httpx
    import keyauth
    from fastapi.testclient import TestClient

    from gateway import app as gateway_app
    from gateway import backends, config, keys, limits
    from whispernib import api_timing
except ImportError as _missing:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = ('gateway dependencies missing (%s); install server/requirements-dev.txt, see the '
               'module docstring' % _missing.name)

KEY = 'test-gateway-key-0123456789'
DAY = 86400
NOON = 1_800_000_000 - (1_800_000_000 % DAY) + 12 * 3600   # 12:00 UTC on some day
WAIT = 5     # the bound on every wait for another thread or task, seconds


def tiny_wav(seconds=0.2, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b'\0\0' * int(rate * seconds))
    return buf.getvalue()


def raw_wav(data, rate=16000, channels=1, bits=16, byte_rate=None, tag=1, data_size=None):
    """A WAV the test controls byte for byte: the header fields may lie. `byte_rate` and
    `data_size` default to the true values."""
    if byte_rate is None:
        byte_rate = rate * channels * bits // 8
    fmt = struct.pack('<HHIIHH', tag, channels, rate, byte_rate, max(1, channels * bits // 8),
                      bits)
    size = len(data) if data_size is None else data_size
    body = b'WAVE' + b'fmt ' + struct.pack('<I', len(fmt)) + fmt + b'data' + \
        struct.pack('<I', size) + data
    return b'RIFF' + struct.pack('<I', len(body)) + body


def riff(*chunks):
    """A RIFF/WAVE file from (id, payload) chunks, in the order given."""
    body = b'WAVE'
    for chunk_id, payload in chunks:
        body += chunk_id + struct.pack('<I', len(payload)) + payload + b'\0' * (len(payload) & 1)
    return b'RIFF' + struct.pack('<I', len(body)) + body


def fmt_payload(rate=16000, channels=1, bits=16, tag=1):
    return struct.pack('<HHIIHH', tag, channels, rate, rate * channels * bits // 8,
                       max(1, channels * bits // 8), bits)


# The SubFormat GUIDs of WAVE_FORMAT_EXTENSIBLE: format code, then the Microsoft base GUID.
_GUID_BASE = bytes.fromhex('000000001000800000aa00389b71')[2:]
GUID_PCM = struct.pack('<I', 1) + _GUID_BASE
GUID_FLOAT = struct.pack('<I', 3) + _GUID_BASE


def extensible_payload(rate=16000, channels=1, bits=16, subformat=GUID_PCM, cb=22):
    """A WAVE_FORMAT_EXTENSIBLE fmt chunk: the 18-byte header with cbSize, then (when cbSize is
    22) valid bits, channel mask and the 16-byte SubFormat GUID."""
    head = struct.pack('<HHIIHH', 0xFFFE, channels, rate, rate * channels * bits // 8,
                       max(1, channels * bits // 8), bits)
    return head + struct.pack('<HHI', cb, bits, 0) + subformat


class Clock:
    def __init__(self, now=float(NOON)):
        self.now = now

    def __call__(self):
        return self.now


def auth(key=KEY):
    return {'Authorization': 'Bearer ' + key}


def post(client, audio=None, key=KEY, **fields):
    files = {'file': ('a.wav', tiny_wav() if audio is None else audio, 'audio/wav')}
    return client.post('/v1/audio/transcriptions', data=fields, files=files,
                       headers=auth(key) if key is not None else {})


async def asgi_post(app, headers, chunks):
    """Drive the ASGI app directly with a scripted request body. Returns (status, headers,
    body, chunks_the_app_asked_for): the count is how a test proves the app stopped reading."""
    state = {'asked': 0}
    sent = []

    async def receive():
        i = state['asked']
        if i < len(chunks):
            state['asked'] = i + 1
            return {'type': 'http.request', 'body': chunks[i], 'more_body': i + 1 < len(chunks)}
        return {'type': 'http.disconnect'}

    async def send(message):
        sent.append(message)

    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
             'path': '/v1/audio/transcriptions', 'raw_path': b'/v1/audio/transcriptions',
             'query_string': b'', 'root_path': '', 'scheme': 'http', 'server': ('test', 80),
             'client': ('127.0.0.1', 1),
             'headers': [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    await app(scope, receive, send)
    start = next(m for m in sent if m['type'] == 'http.response.start')
    body = b''.join(m.get('body', b'') for m in sent if m['type'] == 'http.response.body')
    return (start['status'], {k.decode(): v.decode() for k, v in start['headers']}, body,
            state['asked'])


def multipart_chunks(file_chunks, boundary='XB'):
    head = ('--%s\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
            'Content-Type: audio/wav\r\n\r\n' % boundary).encode()
    return [head] + list(file_chunks) + [('\r\n--%s--\r\n' % boundary).encode()]


# ---- DecodeQueue -----------------------------------------------------------------------------

@unittest.skipIf(MISSING, MISSING)
class DecodeQueueTest(unittest.IsolatedAsyncioTestCase):
    async def holder(self, queue):
        """A task that takes a slot and keeps it until `release` is set."""
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold():
            async with queue:
                entered.set()
                await release.wait()
        task = asyncio.create_task(hold())
        await asyncio.wait_for(entered.wait(), WAIT)
        self.addCleanup(release.set)
        return task, release

    async def test_admits_up_to_max_concurrent_at_once(self):
        queue = limits.DecodeQueue(max_concurrent=2, queue_max=0, queue_timeout_s=WAIT)
        first, release_first = await self.holder(queue)
        second, release_second = await self.holder(queue)
        self.assertEqual((queue.running, queue.waiting), (2, 0))
        with self.assertRaises(limits.QueueFull):   # a third finds both slots taken, no queue
            async with queue:
                self.fail('a third decode was admitted')
        release_first.set()
        release_second.set()
        await asyncio.gather(first, second)
        self.assertEqual((queue.running, queue.waiting), (0, 0))

    async def test_waiter_runs_after_the_slot_is_released(self):
        queue = limits.DecodeQueue(max_concurrent=1, queue_max=1, queue_timeout_s=WAIT)
        parked = asyncio.Event()
        queue.on_wait = parked.set
        first, release = await self.holder(queue)

        async def waiter():
            async with queue:
                return 'ran'
        task = asyncio.create_task(waiter())
        await asyncio.wait_for(parked.wait(), WAIT)
        self.assertEqual((queue.running, queue.waiting), (1, 1))
        self.assertFalse(task.done())
        release.set()
        self.assertEqual(await asyncio.wait_for(task, WAIT), 'ran')
        await first
        self.assertEqual((queue.running, queue.waiting), (0, 0))

    async def test_full_queue_raises_queue_full_with_retry_after(self):
        queue = limits.DecodeQueue(max_concurrent=1, queue_max=1, queue_timeout_s=WAIT,
                                   retry_after_s=7)
        parked = asyncio.Event()
        queue.on_wait = parked.set
        first, release = await self.holder(queue)

        async def waiter():
            async with queue:
                pass
        task = asyncio.create_task(waiter())
        await asyncio.wait_for(parked.wait(), WAIT)
        with self.assertRaises(limits.QueueFull) as caught:
            async with queue:
                self.fail('admitted past a full queue')
        self.assertEqual(caught.exception.retry_after_s, 7)
        self.assertEqual(caught.exception.reason, 'full')
        self.assertEqual(queue.waiting, 1)    # the refused request never counted as waiting
        release.set()
        await asyncio.gather(first, task)

    async def test_zero_queue_max_refuses_whenever_busy(self):
        queue = limits.DecodeQueue(max_concurrent=1, queue_max=0, queue_timeout_s=WAIT)
        async with queue:       # free: admitted at once
            pass
        first, release = await self.holder(queue)
        with self.assertRaises(limits.QueueFull):
            async with queue:
                self.fail('admitted past a zero-length queue')
        release.set()
        await first

    async def test_waiter_times_out_as_queue_full_and_leaks_nothing(self):
        queue = limits.DecodeQueue(max_concurrent=1, queue_max=4, queue_timeout_s=0.05)
        first, release = await self.holder(queue)
        with self.assertRaises(limits.QueueFull) as caught:
            async with queue:
                self.fail('the holder never released, yet a waiter was admitted')
        self.assertEqual(caught.exception.reason, 'timeout')
        self.assertEqual((queue.running, queue.waiting), (1, 0))
        release.set()
        await first
        async with queue:       # the slot is usable: the timed-out waiter took nothing
            self.assertEqual(queue.running, 1)
        self.assertEqual(queue.running, 0)

    async def test_cancelled_waiter_leaks_nothing(self):
        queue = limits.DecodeQueue(max_concurrent=1, queue_max=4, queue_timeout_s=WAIT)
        parked = asyncio.Event()
        queue.on_wait = parked.set
        first, release = await self.holder(queue)

        async def waiter():
            async with queue:
                pass
        task = asyncio.create_task(waiter())
        await asyncio.wait_for(parked.wait(), WAIT)
        task.cancel()       # a client that hung up while queued
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual((queue.running, queue.waiting), (1, 0))
        release.set()
        await first
        async with queue:
            pass
        self.assertEqual((queue.running, queue.waiting), (0, 0))

    async def test_slot_released_when_the_decode_raises(self):
        queue = limits.DecodeQueue(max_concurrent=1, queue_max=0, queue_timeout_s=WAIT)
        with self.assertRaises(RuntimeError):
            async with queue:
                raise RuntimeError('decode failed')
        async with queue:       # not stuck: a failed decode gave its slot back
            pass

    async def test_waiters_are_served_in_arrival_order(self):
        queue = limits.DecodeQueue(max_concurrent=1, queue_max=3, queue_timeout_s=WAIT)
        order = []
        first, release = await self.holder(queue)

        async def waiter(name):
            async with queue:
                order.append(name)

        tasks = []
        for name in ('a', 'b', 'c'):
            parked = asyncio.Event()
            queue.on_wait = parked.set
            tasks.append(asyncio.create_task(waiter(name)))
            await asyncio.wait_for(parked.wait(), WAIT)
        release.set()
        await asyncio.gather(first, *tasks)
        self.assertEqual(order, ['a', 'b', 'c'])

    def test_invalid_sizes_are_refused(self):
        for kwargs in ({'max_concurrent': 0}, {'queue_max': -1}, {'queue_timeout_s': -1}):
            with self.subTest(kwargs):
                with self.assertRaises(ValueError):
                    limits.DecodeQueue(**{'max_concurrent': 1, 'queue_max': 1,
                                          'queue_timeout_s': 1.0, **kwargs})


# ---- RateLimiter, Quota, audio_seconds -------------------------------------------------------

@unittest.skipIf(MISSING, MISSING)
class RateLimiterTest(unittest.TestCase):
    def test_burst_up_to_the_rate_then_refused_with_the_wait(self):
        clock = Clock(1000.0)
        limiter = limits.RateLimiter(4, clock=clock)    # 4 a minute: one token every 15 s
        for _ in range(4):
            self.assertEqual(limiter.acquire('k'), 0.0)
        wait = limiter.acquire('k')
        self.assertAlmostEqual(wait, 15.0)
        clock.now += 14.0
        self.assertAlmostEqual(limiter.acquire('k'), 1.0)   # refused again, 1 s to go
        clock.now += 1.0
        self.assertEqual(limiter.acquire('k'), 0.0)
        self.assertGreater(limiter.acquire('k'), 0.0)       # the token is spent

    def test_idle_time_never_banks_more_than_a_burst(self):
        clock = Clock(1000.0)
        limiter = limits.RateLimiter(2, clock=clock)
        clock.now += 3600
        self.assertEqual([limiter.acquire('k') for _ in range(2)], [0.0, 0.0])
        self.assertGreater(limiter.acquire('k'), 0.0)

    def test_keys_are_independent(self):
        limiter = limits.RateLimiter(1, clock=Clock())
        self.assertEqual(limiter.acquire(1), 0.0)
        self.assertGreater(limiter.acquire(1), 0.0)
        self.assertEqual(limiter.acquire(2), 0.0)

    def test_a_refused_request_does_not_deepen_the_debt(self):
        clock = Clock()
        limiter = limits.RateLimiter(1, clock=clock)
        limiter.acquire('k')
        for _ in range(50):
            limiter.acquire('k')
        clock.now += 60.0       # one full interval later the key is admitted again
        self.assertEqual(limiter.acquire('k'), 0.0)

    def test_rate_must_be_positive(self):
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                limits.RateLimiter(bad)


@unittest.skipIf(MISSING, MISSING)
class QuotaTest(unittest.TestCase):
    def test_reserve_until_the_day_is_used_up(self):
        clock = Clock()
        quota = limits.Quota(10, clock=clock)
        self.assertEqual(quota.reserve('k', 4.0), 0.0)
        self.assertEqual(quota.reserve('k', 6.0), 0.0)      # exactly the limit is allowed
        wait = quota.reserve('k', 0.5)
        self.assertEqual(wait, 12 * 3600)                    # NOON: twelve hours to 00:00 UTC
        self.assertEqual(quota.reserve('other', 10.0), 0.0)  # per key

    def test_resets_at_midnight_utc(self):
        clock = Clock(float(NOON))
        quota = limits.Quota(10, clock=clock)
        self.assertEqual(quota.reserve('k', 10.0), 0.0)
        self.assertGreater(quota.reserve('k', 1.0), 0.0)
        clock.now = float(NOON + 12 * 3600 - 1)             # one second before midnight
        self.assertEqual(quota.reserve('k', 1.0), 1.0)
        clock.now = float(NOON + 12 * 3600)                 # 00:00 UTC
        self.assertEqual(quota.reserve('k', 10.0), 0.0)

    def test_refund_gives_the_seconds_back(self):
        quota = limits.Quota(10, clock=Clock())
        quota.reserve('k', 8.0)
        self.assertGreater(quota.reserve('k', 5.0), 0.0)
        quota.refund('k', 8.0)
        self.assertEqual(quota.reserve('k', 10.0), 0.0)
        quota.refund('k', 999.0)        # never below zero
        self.assertEqual(quota.reserve('k', 10.0), 0.0)

    def test_a_refund_from_yesterday_does_not_touch_today(self):
        clock = Clock()
        quota = limits.Quota(10, clock=clock)
        quota.reserve('k', 10.0)
        day = quota.day_of(clock.now)
        clock.now += DAY
        quota.reserve('k', 10.0)
        quota.refund('k', 10.0, day=day)
        self.assertGreater(quota.reserve('k', 1.0), 0.0)


@unittest.skipIf(MISSING, MISSING)
class AudioSecondsTest(unittest.TestCase):
    # The price is max(what the header's format says, size / 32000): the second term is the
    # app's own format (16 kHz 16-bit mono), so no header can make audio cheaper than that.
    def test_a_wav_is_priced_by_its_format_or_by_its_size_whichever_is_more(self):
        wav = tiny_wav(2.0)             # the app's format: the size term is the larger by 44 bytes
        self.assertAlmostEqual(limits.audio_seconds(wav), len(wav) / 32000, places=6)
        slow = tiny_wav(1.5, rate=8000)  # 8 kHz: 1.5 s lasts longer than 32000 B/s would say
        self.assertAlmostEqual(limits.audio_seconds(slow), 1.5, places=3)
        self.assertGreater(limits.audio_seconds(slow), len(slow) / 32000)

    def test_a_header_claiming_more_than_the_body_holds_is_capped_by_the_body(self):
        wav = tiny_wav(2.0)
        cut = wav[:44 + 16000]          # header says 2 s, one half-second of samples present
        self.assertAlmostEqual(limits.audio_seconds(cut), len(cut) / 32000, places=6)
        slow = tiny_wav(2.0, rate=8000)[:44 + 16000]    # one second present of a claimed two
        self.assertAlmostEqual(limits.audio_seconds(slow), 1.0, places=3)

    def test_other_formats_are_counted_by_bytes_over_32000(self):
        self.assertEqual(limits.audio_seconds(b'ID3' + b'\0' * 63997), 2.0)
        self.assertEqual(limits.audio_seconds(b''), 0.0)
        self.assertEqual(limits.audio_seconds(b'RIFF-not-really-a-wave-file'),
                         len(b'RIFF-not-really-a-wave-file') / 32000)

    # The header is the client's: nothing in it may make an upload cheaper than its bytes say.
    def test_a_huge_byte_rate_in_the_header_is_not_trusted(self):
        for byte_rate in (0xFFFFFFFF, 0x7FFFFFFF, 10**6):
            with self.subTest(byte_rate=byte_rate):
                audio = raw_wav(b'\0' * 64000, byte_rate=byte_rate)
                self.assertGreaterEqual(limits.audio_seconds(audio), 64000 / 32000)

    def test_a_zero_byte_rate_does_not_change_the_charge(self):
        honest = raw_wav(b'\0' * 64000)
        lying = raw_wav(b'\0' * 64000, byte_rate=0)
        self.assertEqual(limits.audio_seconds(lying), limits.audio_seconds(honest))

    def test_an_implausible_format_is_charged_by_its_bytes(self):
        data = b'\0' * 64000
        for name, kwargs in (('sample_rate 1', {'rate': 1}), ('sample_rate 0', {'rate': 0}),
                             ('sample_rate 10 MHz', {'rate': 10_000_000}),
                             ('0 channels', {'channels': 0}), ('200 channels', {'channels': 200}),
                             ('12 bits', {'bits': 12}), ('0 bits', {'bits': 0}),
                             ('unknown format tag', {'tag': 85})):
            with self.subTest(name):
                audio = raw_wav(data, **kwargs)
                self.assertGreaterEqual(limits.audio_seconds(audio), len(audio) / 32000)

    def test_a_lying_data_chunk_size_does_not_hide_the_samples_present(self):
        for declared in (0, 1, 1000, 0xFFFFFFFF):
            with self.subTest(declared=declared):
                audio = raw_wav(b'\0' * 64000, data_size=declared)
                self.assertEqual(limits.audio_seconds(audio),
                                 limits.audio_seconds(raw_wav(b'\0' * 64000)))
                self.assertGreaterEqual(limits.audio_seconds(audio), len(audio) / 32000)

    def test_every_plausible_format_is_priced_by_its_format_or_its_size(self):
        for rate, channels, bits, tag in ((8000, 1, 8, 1), (44100, 2, 16, 1), (48000, 1, 24, 1),
                                          (16000, 1, 32, 1), (16000, 1, 32, 3),
                                          (192000, 8, 32, 1)):
            with self.subTest(rate=rate, channels=channels, bits=bits, tag=tag):
                per_second = rate * channels * bits // 8
                audio = raw_wav(b'\0' * (per_second * 3), rate=rate, channels=channels,
                                bits=bits, tag=tag)
                self.assertAlmostEqual(limits.audio_seconds(audio),
                                       max(3.0, len(audio) / 32000), places=6)

    def test_no_header_makes_a_wav_cheaper_than_its_size_over_32000(self):
        data = b'\0' * (25 * 1024 * 1024)
        for name, audio in (
                ('densest format', raw_wav(data, rate=192000, channels=8, bits=32)),
                ('huge byte rate', raw_wav(data, byte_rate=0xFFFFFFFF)),
                ('tiny data size', raw_wav(data, data_size=1)),
                ('float32 stereo', raw_wav(data, rate=96000, channels=2, bits=32, tag=3))):
            with self.subTest(name):
                self.assertGreaterEqual(limits.audio_seconds(audio), len(audio) / 32000)
                self.assertGreater(limits.audio_seconds(audio), 800)    # 25 MiB is ~819 s

    # The decoder (ffmpeg) reads the FIRST fmt chunk; a second one must not be able to
    # re-describe the audio to the pricing code only.
    def test_more_than_one_fmt_chunk_is_priced_by_size(self):
        data = b'\0' * 64000
        dense = fmt_payload(rate=192000, channels=8, bits=32)
        honest = fmt_payload()
        slow = fmt_payload(rate=8000, channels=1, bits=8)
        for name, chunks in (('dense first', [(b'fmt ', dense), (b'fmt ', honest)]),
                             ('dense last', [(b'fmt ', honest), (b'fmt ', dense)]),
                             ('slow first', [(b'fmt ', slow), (b'fmt ', dense)]),
                             # the last chunk alone would price this at 8 kHz 8-bit: 8 s
                             ('slow last', [(b'fmt ', dense), (b'fmt ', slow)]),
                             ('same twice', [(b'fmt ', slow), (b'fmt ', slow)])):
            with self.subTest(name):
                audio = riff(*chunks, (b'data', data))
                self.assertEqual(limits.audio_seconds(audio), len(audio) / 32000)

    def test_one_fmt_chunk_among_other_chunks_still_parses(self):
        audio = riff((b'LIST', b'INFOxxxxx'), (b'fmt ', fmt_payload(rate=8000, bits=8)),
                     (b'fact', b'\0\0\0\0'), (b'data', b'\0' * 16000))
        self.assertAlmostEqual(limits.audio_seconds(audio), 2.0, places=3)

    # WAVE_FORMAT_EXTENSIBLE: only a well-formed header with a PCM or IEEE-float SubFormat.
    def test_a_valid_extensible_header_is_priced_by_its_format(self):
        for subformat in (GUID_PCM, GUID_FLOAT):
            with self.subTest(subformat[:2]):
                bits = 32 if subformat == GUID_FLOAT else 8
                audio = riff((b'fmt ', extensible_payload(rate=8000, bits=bits,
                                                          subformat=subformat)),
                             (b'data', b'\0' * (8000 * bits // 8 * 2)))
                self.assertAlmostEqual(limits._wav_seconds(audio), 2.0, places=3)

    def test_a_malformed_extensible_header_is_priced_by_size(self):
        data = b'\0' * 16000       # 2 s if read as 8 kHz 8-bit, 0.5 s by size
        good = extensible_payload(rate=8000, bits=8)
        for name, payload in (
                ('cbSize too small', extensible_payload(rate=8000, bits=8, cb=0)),
                ('cbSize 21', extensible_payload(rate=8000, bits=8, cb=21)),
                ('chunk too short for the GUID', good[:30]),
                ('no SubFormat GUID', good[:24]),
                ('compressed SubFormat', extensible_payload(rate=8000, bits=8,
                                                            subformat=GUID_PCM[:2] + b'\x55'
                                                            + GUID_PCM[3:])),
                ('MP3 format code', extensible_payload(rate=8000, bits=8,
                                                       subformat=b'\x55\x00' + GUID_PCM[2:])),
                ('GUID tail is not the Microsoft base',
                 extensible_payload(rate=8000, bits=8, subformat=GUID_PCM[:4] + b'\xff' * 12)),
                ('float with 16 bits', extensible_payload(rate=8000, bits=16,
                                                          subformat=GUID_FLOAT))):
            with self.subTest(name):
                audio = riff((b'fmt ', payload), (b'data', data))
                self.assertEqual(limits.audio_seconds(audio), len(audio) / 32000)
        self.assertAlmostEqual(limits.audio_seconds(riff((b'fmt ', good), (b'data', data))),
                               2.0, places=3)    # control: the unspoiled header is accepted


# ---- through the HTTP endpoint ---------------------------------------------------------------

@unittest.skipIf(MISSING, MISSING)
class LimitsCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.clock = Clock()
        self.threads = []

    def build(self, backend, **settings):
        key_file = os.path.join(self.tmp, 'keys')
        with open(key_file, 'w', encoding='utf-8') as f:
            f.write(KEY + '\n')
        values = {'backend': 'fake', 'key_file': key_file}
        values.update(settings)
        app = gateway_app.create_app(config.Settings(_env_file=None, **values), backend,
                                     clock=self.clock)
        return app

    def client(self, backend, **settings):
        client = TestClient(self.build(backend, **settings))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def start(self, client, outcome, name, audio=None):
        """POST in a thread; the reply lands in outcome[name]."""
        thread = threading.Thread(target=lambda: outcome.__setitem__(name, post(client, audio)),
                                  daemon=True)
        self.threads.append(thread)
        thread.start()
        return thread

    def hold(self, gate):
        """Call right after client(). Cleanups run last-in first, so even after a failed
        assertion the gate opens, then every start()ed thread is joined, and only then does the
        client shut down: a TestClient closed with requests in flight can hang."""
        self.addCleanup(self.join_threads)
        self.addCleanup(gate.set)

    def join_threads(self):
        for thread in self.threads:
            thread.join(WAIT)


class QueueEndpointTest(LimitsCase):
    def parked(self, client):
        """An Event set when a request starts waiting in the decode queue."""
        event = threading.Event()
        client.app.state.decode_queue.on_wait = event.set
        return event

    def test_queue_full_is_503_with_retry_after(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=1, queue_timeout_s=60)
        self.hold(gate)
        parked = self.parked(client)
        outcome = {}
        first = self.start(client, outcome, 'first')
        self.assertTrue(started.wait(WAIT), 'the first decode never started')
        second = self.start(client, outcome, 'second')
        self.assertTrue(parked.wait(WAIT), 'the second request never queued')

        reply = post(client)        # decode busy, queue full
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(reply.headers['Retry-After'], str(gateway_app.RETRY_AFTER_S))
        error = reply.json()['error']
        self.assertEqual((error['type'], error['code']), ('server_error', 'queue_full'))
        self.assertEqual(len(backend.calls), 1, 'a refused request reached the backend')

        gate.set()
        first.join(WAIT)
        second.join(WAIT)
        self.assertEqual((outcome['first'].status_code, outcome['second'].status_code), (200, 200))
        self.assertEqual(post(client).status_code, 200)     # drained: admitted again

    def test_a_key_revoked_while_its_request_waits_is_not_decoded(self):
        # #355: the key was good when the request came in and is revoked before its turn
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        db = os.path.join(self.tmp, 'keys.db')
        elsewhere = keys.KeyStore(db)               # as keyctl: another process, another cache
        revoked = elsewhere.issue(('corp', 'alice'), 'laptop')
        client = self.client(backend, key_db=db, queue_max=2, queue_timeout_s=60)
        self.hold(gate)
        parked = self.parked(client)
        outcome = {}
        first = self.start(client, outcome, 'first')
        self.assertTrue(started.wait(WAIT), 'the first decode never started')
        second = threading.Thread(
            target=lambda: outcome.__setitem__('second', post(client, key=revoked)), daemon=True)
        self.threads.append(second)
        second.start()
        self.assertTrue(parked.wait(WAIT), 'the second request never queued')

        self.assertEqual(len(elsewhere.revoke_owner(('corp', 'alice'))), 1)
        gate.set()
        first.join(WAIT)
        second.join(WAIT)
        self.assertEqual((outcome['first'].status_code, outcome['second'].status_code), (200, 401))
        self.assertEqual(len(backend.calls), 1, 'the revoked key reached the backend')

    def test_nor_when_the_slot_is_taken_while_the_gateway_looks_whether_the_client_is_there(self):
        # #357: that look (limits.Caller) lets another request run; the slot was still free before it
        gate, started, looking = threading.Event(), threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        db = os.path.join(self.tmp, 'keys.db')
        elsewhere = keys.KeyStore(db)
        revoked = elsewhere.issue(('corp', 'alice'), 'laptop')

        class SlowLook(limits.Caller):
            async def __aenter__(self):
                if not looking.is_set():            # the first request that comes: the revoked one
                    looking.set()
                    await asyncio.to_thread(started.wait, WAIT)
                return await super().__aenter__()
        original, limits.Caller = limits.Caller, SlowLook
        self.addCleanup(setattr, limits, 'Caller', original)
        client = self.client(backend, key_db=db, queue_max=2, queue_timeout_s=60)
        self.hold(gate)
        parked = self.parked(client)
        outcome = {}
        second = threading.Thread(
            target=lambda: outcome.__setitem__('second', post(client, key=revoked)), daemon=True)
        self.threads.append(second)
        second.start()
        self.assertTrue(looking.wait(WAIT), 'the request never came so far')
        first = self.start(client, outcome, 'first')
        self.assertTrue(parked.wait(WAIT), 'the second request never queued')

        self.assertEqual(len(elsewhere.revoke_owner(('corp', 'alice'))), 1)
        gate.set()
        first.join(WAIT)
        second.join(WAIT)
        self.assertEqual((outcome['first'].status_code, outcome['second'].status_code), (200, 401))
        self.assertEqual(len(backend.calls), 1, 'the revoked key reached the backend')

    def test_a_queued_request_reports_its_wait_and_a_held_one_its_decode(self):
        # #47: Server-Timing splits the server's time into the wait for a slot and the decode
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=2, queue_timeout_s=60)
        self.hold(gate)
        parked = self.parked(client)
        outcome = {}
        first = self.start(client, outcome, 'first')
        self.assertTrue(started.wait(WAIT), 'the first decode never started')
        second = self.start(client, outcome, 'second')
        self.assertTrue(parked.wait(WAIT), 'the second request never queued')
        # Times are measured by the server, so a stall of the process lengthens them, never
        # shortens them: the lower bounds (>= HELD) are safe; the upper bounds sit at 0.5 s, far
        # enough above a normal run (milliseconds) for a stall of 0.4 s, and below `held`, which
        # is what wrong bookkeeping (the wait counted as decoding) would show.
        held = 0.6
        time.sleep(held)            # both now take at least this long: one decoding, one waiting
        gate.set()
        first.join(WAIT)
        second.join(WAIT)
        timing = {name: api_timing.parse_server_timing(outcome[name].headers['server-timing'])
                  for name in ('first', 'second')}
        self.assertLess(timing['first']['queue'], 0.5, 'the first request did not wait')
        self.assertGreaterEqual(timing['first']['decode'], held - 0.05)
        self.assertGreaterEqual(timing['second']['queue'], held - 0.05)
        self.assertLess(timing['second']['decode'], 0.5,
                        'the wait must not be counted as decoding')

    def test_a_refused_queue_reply_has_no_server_timing(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=0, queue_timeout_s=60)
        self.hold(gate)
        outcome = {}
        first = self.start(client, outcome, 'first')
        self.assertTrue(started.wait(WAIT))
        reply = post(client)
        self.assertEqual(reply.status_code, 503)
        self.assertNotIn('server-timing', reply.headers)
        gate.set()
        first.join(WAIT)

    def test_queue_timeout_is_503(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=4, queue_timeout_s=0.1)
        self.hold(gate)
        outcome = {}
        first = self.start(client, outcome, 'first')
        self.assertTrue(started.wait(WAIT))
        reply = post(client)        # the holder never releases: this waiter must time out
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(reply.headers['Retry-After'], str(gateway_app.RETRY_AFTER_S))
        self.assertEqual(reply.json()['error']['code'], 'queue_timeout')
        self.assertEqual(len(backend.calls), 1)
        gate.set()
        first.join(WAIT)
        self.assertEqual(outcome['first'].status_code, 200)

    def test_four_concurrent_requests_get_503_never_a_timeout(self):
        # Success criterion S4 of the server plan: at concurrency 4 the bounded queue refuses
        # with 503 + Retry-After instead of letting requests hang until a client timeout.
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=1, queue_timeout_s=60)
        self.hold(gate)
        parked = self.parked(client)
        outcome = {}
        threads = [self.start(client, outcome, 'decoding')]
        self.assertTrue(started.wait(WAIT))
        threads.append(self.start(client, outcome, 'queued'))
        self.assertTrue(parked.wait(WAIT))
        refused = [self.start(client, outcome, 'refused-%d' % i) for i in (1, 2)]
        for thread in refused:
            thread.join(WAIT)
            self.assertFalse(thread.is_alive(),
                             'a request beyond the queue is still waiting: a timeout, not a 503')
        for name in ('refused-1', 'refused-2'):
            self.assertEqual(outcome[name].status_code, 503)
            self.assertIn('Retry-After', outcome[name].headers)
        gate.set()
        for thread in threads:
            thread.join(WAIT)
        self.assertEqual((outcome['decoding'].status_code, outcome['queued'].status_code),
                         (200, 200))
        self.assertEqual(len(backend.calls), 2)

    def test_max_concurrent_setting_allows_that_many_decodes(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, max_concurrent=2, queue_max=0)
        self.hold(gate)
        outcome = {}
        first = self.start(client, outcome, 'first')
        self.assertTrue(started.wait(WAIT))
        started.clear()
        second = self.start(client, outcome, 'second')
        self.assertTrue(started.wait(WAIT), 'the second decode was not admitted')
        self.assertEqual(post(client).status_code, 503)     # a third finds no slot, no queue
        gate.set()
        first.join(WAIT)
        second.join(WAIT)
        self.assertEqual((outcome['first'].status_code, outcome['second'].status_code), (200, 200))

    def test_the_queue_is_as_wide_as_the_backend_says_unless_a_number_is_set(self):
        """#466. What a width means for the requests: the test above."""
        for said, number, width in ((None, None, 1), (3, None, 3), (3, 1, 1), (None, 2, 2)):
            backend = backends.FakeBackend()
            backend.parallel_transcriptions = said
            client = self.client(backend, **({} if number is None else {'max_concurrent': number}))
            self.assertEqual(client.app.state.decode_queue.max_concurrent, width, (said, number))

    def test_health_answers_while_the_queue_is_full(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=0)
        self.hold(gate)
        outcome = {}
        first = self.start(client, outcome, 'first')
        self.assertTrue(started.wait(WAIT))
        self.assertEqual(post(client).status_code, 503)     # control: the queue is full
        self.assertEqual(client.get('/health').status_code, 200)
        gate.set()
        first.join(WAIT)

    def test_backend_failure_gives_the_slot_back(self):
        class Failing(backends.FakeBackend):
            async def transcribe(self, audio, filename, fields):
                raise backends.BackendError('unavailable')

        client = self.client(Failing(), queue_max=0)
        for _ in range(3):      # each answers 503 from the backend, none from a stuck queue
            reply = post(client)
            self.assertEqual(reply.status_code, 503)
            self.assertEqual(reply.json()['error']['code'], 'backend_unavailable')


class RateLimitEndpointTest(LimitsCase):
    def test_rate_limit_is_429_with_retry_after(self):
        backend = backends.FakeBackend()
        client = self.client(backend, rate_limit_per_minute=2)
        self.assertEqual(post(client).status_code, 200)
        self.assertEqual(post(client).status_code, 200)
        reply = post(client)
        self.assertEqual(reply.status_code, 429)
        self.assertEqual(reply.headers['Retry-After'], '30')
        error = reply.json()['error']
        self.assertEqual((error['type'], error['code']), ('rate_limit_error', 'rate_limited'))
        self.assertEqual(len(backend.calls), 2)
        self.clock.now += 30
        self.assertEqual(post(client).status_code, 200)

    def test_rate_limit_is_per_key(self):
        db = os.path.join(self.tmp, 'keys.db')
        store = keys.KeyStore(db, clock=self.clock)
        first, second = store.issue(('github', 'a'), 'one'), store.issue(('github', 'b'), 'two')
        app = gateway_app.create_app(
            config.Settings(_env_file=None, backend='fake', key_db=db,
                            key_file=os.path.join(self.tmp, 'absent'), rate_limit_per_minute=1),
            backends.FakeBackend(), clock=self.clock)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.assertEqual(post(client, key=first).status_code, 200)
        self.assertEqual(post(client, key=first).status_code, 429)
        self.assertEqual(post(client, key=second).status_code, 200)    # another key, own bucket

    def test_unauthenticated_requests_do_not_spend_a_keys_budget(self):
        client = self.client(backends.FakeBackend(), rate_limit_per_minute=1)
        for _ in range(3):
            self.assertEqual(post(client, key='wrong-key').status_code, 401)
        self.assertEqual(post(client).status_code, 200)

    def test_a_rate_limited_request_is_refused_before_its_body_is_read(self):
        client = self.client(backends.FakeBackend(), rate_limit_per_minute=1)
        self.assertEqual(post(client).status_code, 200)
        chunks = multipart_chunks([b'\0' * 1024] * 10)
        status, headers, _, asked = asyncio.run(asgi_post(client.app, {
            'authorization': 'Bearer ' + KEY,
            'content-type': 'multipart/form-data; boundary=XB'}, chunks))
        self.assertEqual(status, 429)
        self.assertIn('retry-after', headers)
        self.assertEqual(asked, 0)

    def test_health_not_rate_limited(self):
        client = self.client(backends.FakeBackend(), rate_limit_per_minute=1)
        self.assertEqual(post(client).status_code, 200)
        self.assertEqual(post(client).status_code, 429)      # control: the limit is live
        for _ in range(30):
            self.assertEqual(client.get('/health').status_code, 200)

    def test_defaults_set_no_rate_limit_and_no_quota(self):
        client = self.client(backends.FakeBackend())
        for _ in range(30):
            self.assertEqual(post(client).status_code, 200)

    def test_every_principal_has_a_bucket_even_the_static_file_and_open(self):
        key_file = os.path.join(self.tmp, 'keys')
        with open(key_file, 'w', encoding='utf-8') as f:
            f.write(KEY + '\n')
        file_keys = keyauth.load_keys(key_file, allow_no_auth=False)
        file_principal = keys.Authenticator(file_keys=file_keys).authenticate('Bearer ' + KEY)
        self.assertIsNone(file_principal.key_id)
        self.assertEqual(limits.limit_key(file_principal), 'file')
        self.assertEqual(limits.limit_key(keys.OPEN), 'open')
        stored = keys.Principal(7, 'laptop', 'user', None, 'store')
        self.assertEqual(limits.limit_key(stored), 7)
        self.assertNotEqual(limits.limit_key(stored), limits.limit_key(file_principal))


class QuotaEndpointTest(LimitsCase):
    def test_daily_quota_is_429(self):
        backend = backends.FakeBackend()
        client = self.client(backend, daily_audio_seconds=1)
        self.assertEqual(post(client, audio=tiny_wav(0.4)).status_code, 200)
        self.assertEqual(post(client, audio=tiny_wav(0.4)).status_code, 200)
        reply = post(client, audio=tiny_wav(0.4))           # 1.2 s would exceed 1 s
        self.assertEqual(reply.status_code, 429)
        self.assertEqual(reply.headers['Retry-After'], str(12 * 3600))
        error = reply.json()['error']
        self.assertEqual((error['type'], error['code']), ('rate_limit_error', 'quota_exceeded'))
        self.assertEqual(len(backend.calls), 2)
        self.clock.now += 12 * 3600                          # 00:00 UTC: a new day
        self.assertEqual(post(client, audio=tiny_wav(0.4)).status_code, 200)

    def failing(self, error):
        class Failing(backends.FakeBackend):
            async def transcribe(self, audio, filename, fields):
                raise error
        return Failing()

    def test_work_the_upstream_never_took_is_refunded(self):
        for name, error, status in (
                ('not reachable', backends.BackendError('unavailable', processed=False), 503),
                ('unknown model', backends.BackendError('no_model', 404, processed=False), 422),
                ('gateway key refused',
                 backends.BackendError('unavailable', 403, processed=False), 503),
                ('too large', backends.BackendError('too_large', 413, processed=False), 413)):
            with self.subTest(name):
                client = self.client(self.failing(error), daily_audio_seconds=1)
                for _ in range(4):   # each would exhaust a 1 s quota if the failure were charged
                    self.assertEqual(post(client, audio=tiny_wav(0.9)).status_code, status)

    def test_work_the_upstream_may_have_done_is_charged(self):
        # A client must not be able to make the upstream decode and get the charge back by
        # inducing a timeout or a malformed reply.
        for name, error in (
                ('timeout or malformed reply', backends.BackendError('unavailable')),
                ('upstream 5xx', backends.BackendError('unavailable', 500)),
                ('upstream rejected after reading', backends.BackendError('rejected', 422))):
            with self.subTest(name):
                client = self.client(self.failing(error), daily_audio_seconds=1)
                self.assertEqual(post(client, audio=tiny_wav(0.9)).status_code in (422, 503), True)
                reply = post(client, audio=tiny_wav(0.9))       # 1.8 s of a 1 s day
                self.assertEqual(reply.status_code, 429, name)
                self.assertEqual(reply.json()['error']['code'], 'quota_exceeded')

    def test_a_backend_error_defaults_to_work_done(self):
        self.assertTrue(backends.BackendError('unavailable').processed)
        self.assertFalse(backends.BackendError('unavailable', processed=False).processed)

    def test_a_refused_request_is_not_charged(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=0, daily_audio_seconds=1)
        self.hold(gate)
        outcome = {}
        thread = self.start(client, outcome, 'first', audio=tiny_wav(0.3))
        self.assertTrue(started.wait(WAIT))
        for _ in range(5):      # 503 from the full queue; five charged 0.3 s would be 1.5 s
            self.assertEqual(post(client, audio=tiny_wav(0.3)).status_code, 503)
        gate.set()
        thread.join(WAIT)
        self.assertEqual(outcome['first'].status_code, 200)
        self.assertEqual(post(client, audio=tiny_wav(0.3)).status_code, 200)   # 0.6 s so far

    def test_non_wav_audio_is_counted_by_bytes(self):
        client = self.client(backends.FakeBackend(), daily_audio_seconds=1)
        self.assertEqual(post(client, audio=b'ID3' + b'\0' * 20000).status_code, 200)   # 0.63 s
        self.assertEqual(post(client, audio=b'ID3' + b'\0' * 20000).status_code, 429)


@unittest.skipIf(MISSING, MISSING)
class BackendProcessedTest(unittest.TestCase):
    """Which upstream failures prove the work was never started (`processed` False, so the
    quota is refunded) and which leave it possibly done (True, so it stays charged)."""

    def error_for(self, handler, **kwargs):
        backend = backends.SpeachesBackend(
            'http://upstream.invalid', api_key='k', default_model='m',
            transport=httpx.MockTransport(handler), **kwargs)
        with self.assertRaises(backends.BackendError) as caught:
            asyncio.run(backend.transcribe(b'\0' * 100, 'a.wav', {}))
        return caught.exception

    def status(self, code, **kw):
        return self.error_for(lambda request: httpx.Response(code, json={'detail': 'x'}, **kw))

    def raising(self, exc):
        def handler(request):
            raise exc('simulated', request=request)
        return self.error_for(handler)

    def test_statuses_that_mean_not_processed(self):
        for code, kind in ((401, 'unavailable'), (403, 'unavailable'), (404, 'no_model'),
                           (413, 'too_large')):
            with self.subTest(code):
                err = self.status(code)
                self.assertEqual(err.kind, kind)
                self.assertFalse(err.processed)

    def test_statuses_that_may_follow_work(self):
        for code in (400, 422, 500, 502, 503):
            with self.subTest(code):
                self.assertTrue(self.status(code).processed)

    def test_a_reply_without_text_is_processed(self):
        err = self.error_for(lambda request: httpx.Response(200, json={'nope': 1}))
        self.assertTrue(err.processed)
        err = self.error_for(lambda request: httpx.Response(200, text='not json'))
        self.assertTrue(err.processed)

    def test_connection_failures_before_the_request_was_sent_are_not_processed(self):
        for exc in (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            with self.subTest(exc.__name__):
                self.assertFalse(self.raising(exc).processed)

    def test_failures_after_the_request_was_sent_are_processed(self):
        for exc in (httpx.ReadTimeout, httpx.ReadError, httpx.WriteTimeout,
                    httpx.RemoteProtocolError):
            with self.subTest(exc.__name__):
                self.assertTrue(self.raising(exc).processed)

    def test_a_model_lookup_that_fails_means_nothing_was_sent(self):
        sent = []

        def handler(request):
            sent.append(request.url.path)
            return httpx.Response(500)     # /v1/models fails; no model is configured
        backend = backends.SpeachesBackend('http://upstream.invalid', api_key='k',
                                           transport=httpx.MockTransport(handler))
        with self.assertRaises(backends.BackendError) as caught:
            asyncio.run(backend.transcribe(b'\0' * 100, 'a.wav', {}))
        self.assertEqual(sent, ['/v1/models'])
        self.assertFalse(caught.exception.processed)

    def test_localai_follows_the_same_rules(self):
        backend = backends.LocalAIBackend(
            'http://upstream.invalid', api_key='k',
            transport=httpx.MockTransport(lambda request: httpx.Response(401, json={})))
        with self.assertRaises(backends.BackendError) as caught:
            asyncio.run(backend.transcribe(b'\0' * 100, 'a.wav', {}))
        self.assertFalse(caught.exception.processed)


class UploadLimitEndpointTest(LimitsCase):
    def test_upload_over_limit_is_413_before_reading_all(self):
        backend = backends.FakeBackend()
        client = self.client(backend, max_upload_bytes=100_000)
        chunk = b'\0' * 65536
        total = 200
        chunks = multipart_chunks([chunk] * total)
        status, _, body, asked = asyncio.run(asgi_post(client.app, {
            'authorization': 'Bearer ' + KEY,
            'content-type': 'multipart/form-data; boundary=XB'}, chunks))
        self.assertEqual(status, 413)
        self.assertIn(b'upload_too_large', body)
        # It stopped reading once the cap (plus the allowance for the other parts) was passed.
        allowance = 100_000 + gateway_app.BODY_ALLOWANCE_BYTES
        self.assertLessEqual(asked, allowance // len(chunk) + 3)
        self.assertLess(asked, len(chunks) // 4)
        self.assertEqual(backend.calls, [], 'the backend was called for an oversized upload')

    def test_declared_length_over_limit_is_413_without_reading_the_body(self):
        backend = backends.FakeBackend()
        client = self.client(backend, max_upload_bytes=100_000)
        status, _, _, asked = asyncio.run(asgi_post(client.app, {
            'authorization': 'Bearer ' + KEY, 'content-length': str(10**9),
            'content-type': 'multipart/form-data; boundary=XB'}, multipart_chunks([b'\0'])))
        self.assertEqual(status, 413)
        self.assertEqual(asked, 0)
        self.assertEqual(backend.calls, [])

    def test_unauthenticated_oversized_upload_is_401_not_read(self):
        client = self.client(backends.FakeBackend(), max_upload_bytes=100_000)
        status, _, _, asked = asyncio.run(asgi_post(client.app, {
            'content-length': str(10**9),
            'content-type': 'multipart/form-data; boundary=XB'}, multipart_chunks([b'\0'])))
        self.assertEqual((status, asked), (401, 0))

    def test_a_file_at_the_limit_still_passes_and_one_byte_over_does_not(self):
        backend = backends.FakeBackend()
        client = self.client(backend, max_upload_bytes=1000)
        self.assertEqual(post(client, audio=b'\0' * 1000).status_code, 200)
        self.assertEqual(post(client, audio=b'\0' * 1001).status_code, 413)
        self.assertEqual(len(backend.calls), 1)


if __name__ == '__main__':
    unittest.main()
