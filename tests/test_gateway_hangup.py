# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A client that hangs up frees its place in the gateway (#357).

Before, the gateway went on for a client that was gone: a request that waited was decoded later for
nobody, and the app, which gives up and sends the same recording again, made a busy server busier.

- gone while it WAITS: it leaves the queue at once and is never decoded;
- gone while it is DECODED: a backend that stops when its caller hangs up is hung up on (LocalAI);
  one that decodes to the end anyway (speaches) keeps the place until its end, because a place that
  was free before that would let two decodes run where one is allowed.

The gateway runs in uvicorn on a port of 127.0.0.1 and the clients are plain sockets: a test client
inside the process does not hang up the way a socket does. The stand-in backend counts the decodes
that REALLY run (a decode that nobody can stop runs in a thread of its own), so a place that is
given back too early is seen as two decodes at once.

Run: REQUIRE_GATEWAY_DEPS=1 PYTHONPATH=src:server ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_gateway_hangup -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import asyncio
import io
import json
import logging
import random
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

from wait_support import assert_within, sleep_pump

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MISSING = None
try:
    import httpcore
    import uvicorn

    from gateway import app as gateway_app
    from gateway import backends, config, keys, limits
except ImportError as err:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = 'the gateway dependencies are not installed (server/requirements-dev.txt): %s' % err

WAIT = 20       # the bound on every wait for a socket or a thread, seconds
BOUNDARY = 'XB'


def silence(seconds=0.2):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\0\0' * int(16000 * seconds))
    return buf.getvalue()


def request_bytes(key=None, name=None):
    """A whole transcription request; `name` goes into the `prompt` field, where the stand-in
    backend finds it."""
    parts = b''
    if name is not None:
        parts += ('--%s\r\nContent-Disposition: form-data; name="prompt"\r\n\r\n%s\r\n'
                  % (BOUNDARY, name)).encode()
    parts += ('--%s\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
              'Content-Type: audio/wav\r\n\r\n' % BOUNDARY).encode() + silence()
    parts += ('\r\n--%s--\r\n' % BOUNDARY).encode()
    head = ('POST /v1/audio/transcriptions HTTP/1.1\r\nHost: test\r\nConnection: close\r\n'
            'Content-Type: multipart/form-data; boundary=%s\r\nContent-Length: %d\r\n'
            % (BOUNDARY, len(parts)))
    if key:
        head += 'Authorization: Bearer %s\r\n' % key
    return head.encode() + b'\r\n' + parts


class Client:
    """One client on a socket of its own: it has sent its whole request."""

    def __init__(self, port, **request):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=WAIT)
        self.sock.sendall(request_bytes(**request))

    def hang_up(self):
        self.sock.close()

    def answer(self):
        """(status, the body as JSON), once the whole reply is here."""
        data = b''
        with self.sock:
            while chunk := self.sock.recv(65536):
                data += chunk
        head, _, body = data.partition(b'\r\n\r\n')
        return int(head.split()[1]), json.loads(body)


class Decode:
    """One decode in the stand-in backend: it runs until the test finishes it."""

    def __init__(self, name):
        self.name = name
        self.finish = threading.Event()
        self.state = 'running'          # then 'finished' or 'stopped'


class StandIn:
    """A backend whose decodes the test holds. `stops` False: like speaches, a decode goes on to its
    end whatever its caller does. True: like LocalAI, it ends when its caller is gone."""

    name = 'stand-in'
    capabilities = frozenset()

    def __init__(self, stops=False, at_once=False):
        self.stops_on_hang_up = stops
        self.at_once = at_once          # finish every decode by itself
        self.decodes = []
        self.most = 0
        self._running = 0
        self._lock = threading.Lock()

    async def models(self):
        return ['stand-in-model']

    async def ready(self):
        return True

    def _begin(self, name):
        decode = Decode(name)
        with self._lock:
            self.decodes.append(decode)
            self._running += 1
            self.most = max(self.most, self._running)
        if self.at_once:
            decode.finish.set()
        return decode

    def _end(self, decode, state):
        with self._lock:
            self._running -= 1
        decode.state = state

    async def transcribe(self, audio, filename, fields):
        decode = self._begin(fields.get('prompt'))
        if self.stops_on_hang_up:
            try:
                while not decode.finish.is_set():
                    await asyncio.sleep(0.005)
            except asyncio.CancelledError:
                self._end(decode, 'stopped')
                raise
            self._end(decode, 'finished')
        else:
            done = asyncio.Event()
            loop = asyncio.get_running_loop()

            def run():
                decode.finish.wait(WAIT * 6)
                self._end(decode, 'finished')
                loop.call_soon_threadsafe(done.set)
            threading.Thread(target=run, daemon=True).start()
            await done.wait()
        return 'the text of %s' % decode.name

    def finish_all(self):
        self.at_once = True
        for decode in list(self.decodes):
            decode.finish.set()


class HangUpCase(unittest.TestCase):
    def setUp(self):
        if MISSING:
            self.skipTest(MISSING)
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.tmp = tempfile.TemporaryDirectory(prefix='wn-hangup-')
        self.addCleanup(self.tmp.cleanup)
        self.clients = []

    def serve(self, backend, **settings):
        self.backend = backend
        settings = {'max_concurrent': 1, 'queue_max': 8, 'queue_timeout_s': 120, **settings}
        if 'key_db' not in settings:
            settings['allow_no_auth'] = '1'
        app = gateway_app.create_app(config.Settings(
            backend='fake', key_file='/nonexistent-key-file', **settings), backend)
        self.queue = app.state.decode_queue
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        self.port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level='critical', access_log=False))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()

        def stop():
            for client in self.clients:
                client.hang_up()
            if hasattr(backend, 'finish_all'):
                backend.finish_all()
            server.should_exit = True
            thread.join(WAIT)
            listener.close()
            self.assertFalse(thread.is_alive(), 'the server did not stop')
        self.addCleanup(stop)
        self.until(lambda: server.started, 'the server to listen')

    def until(self, condition, what):
        assert_within(self, condition, what, pump=sleep_pump)

    def client(self, **request):
        client = Client(self.port, **request)
        self.clients.append(client)
        return client

    def until_queue(self, running, waiting):
        self.until(lambda: (self.queue.running, self.queue.waiting) == (running, waiting),
                   'running %d and waiting %d' % (running, waiting))

    def decoding(self, name, **request):
        """A client whose recording is being decoded."""
        client = self.client(name=name, **request)
        self.until(lambda: any(d.name == name for d in list(self.backend.decodes)),
                   'the decode of %s to begin' % name)
        return client

    def waiting(self, name, **request):
        """A client that waits for its place."""
        before = self.queue.waiting
        client = self.client(name=name, **request)
        self.until(lambda: self.queue.waiting == before + 1, '%s to wait' % name)
        return client

    def names(self):
        return [d.name for d in self.backend.decodes]


class WhileWaitingTest(HangUpCase):
    def test_a_waiting_request_leaves_the_queue_at_once_and_is_never_decoded(self):
        # The probe of the issue: one decodes, one waits, both give up.
        self.serve(StandIn())
        first = self.decoding('first')
        second = self.waiting('second')
        first.hang_up()
        second.hang_up()
        self.until_queue(1, 0)          # the first decode still runs; nobody waits any more
        self.backend.finish_all()
        self.until_queue(0, 0)
        self.assertEqual(self.names(), ['first'], 'a recording was decoded for nobody')
        self.assertEqual(self.client(name='control').answer(),
                         (200, {'text': 'the text of control'}))

    def test_the_one_behind_it_moves_up_and_a_listening_client_is_untouched(self):
        self.serve(StandIn(), queue_max=2)
        first = self.decoding('first')
        gone = self.waiting('gone')
        last = self.waiting('last')
        gone.hang_up()
        self.until_queue(1, 1)
        another = self.waiting('another')       # its place in the full queue is free again
        self.backend.finish_all()
        for client, name in ((first, 'first'), (last, 'last'), (another, 'another')):
            self.assertEqual(client.answer(), (200, {'text': 'the text of ' + name}))
        self.assertEqual(self.names(), ['first', 'last', 'another'])
        self.until_queue(0, 0)


class WhileDecodingTest(HangUpCase):
    def test_a_backend_that_goes_on_keeps_the_place_until_its_end(self):
        self.serve(StandIn(stops=False))
        first = self.decoding('first')
        first.hang_up()
        second = self.waiting('second')
        third = self.waiting('third')
        third.hang_up()
        self.until_queue(1, 1)          # the hang-up of the third was seen, so the first one's was
        self.assertEqual(self.names(), ['first'])
        self.backend.decodes[0].finish.set()
        self.until(lambda: self.names() == ['first', 'second'], 'the second to be decoded')
        self.backend.finish_all()
        self.assertEqual(second.answer()[0], 200)
        self.assertEqual(self.backend.most, 1, 'two decodes ran where one is allowed')
        self.until_queue(0, 0)

    def test_a_backend_that_stops_is_hung_up_on_and_the_next_one_begins(self):
        self.serve(StandIn(stops=True))
        first = self.decoding('first')
        second = self.waiting('second')
        first.hang_up()
        self.until(lambda: self.names() == ['first', 'second'], 'the second to be decoded')
        self.assertEqual(self.backend.decodes[0].state, 'stopped')
        self.backend.finish_all()
        self.assertEqual(second.answer(), (200, {'text': 'the text of second'}))
        self.assertEqual(self.backend.most, 1)
        self.until_queue(0, 0)

    def test_a_client_that_goes_at_the_moment_of_its_answer(self):
        # Both orders of "the text is here" and "the client is gone", many times.
        for stops in (False, True):
            with self.subTest(stops=stops):
                self.serve(StandIn(stops=stops))
                for i in range(30):
                    client = self.decoding('n%d' % i)
                    if i % 2:
                        self.backend.decodes[-1].finish.set()
                        client.hang_up()
                    else:
                        client.hang_up()
                        self.backend.decodes[-1].finish.set()
                    self.until_queue(0, 0)
                self.assertEqual(self.backend.most, 1)
                self.backend.finish_all()
                self.assertEqual(self.client(name='control').answer()[0], 200)


class ManyClientsTest(HangUpCase):
    def many(self, stops):
        rng = random.Random(357)
        self.serve(StandIn(stops=stops), max_concurrent=2, queue_max=40)
        kinds = ['leaves'] * 18 + ['listens'] * 22
        rng.shuffle(kinds)
        listening, leaving, answers = [], [], {}
        for i, kind in enumerate(kinds):
            client = self.client(name='%s-%d' % (kind, i))
            (listening if kind == 'listens' else leaving).append(client)
        threads = []
        for i, client in enumerate(listening):
            def read(i=i, client=client):
                answers[i] = client.answer()
            threads.append(threading.Thread(target=read, daemon=True))
            threads[-1].start()
        finished = 0
        while leaving:                  # hang-ups and ends of decodes in a random order
            if rng.random() < 0.6:
                leaving.pop(rng.randrange(len(leaving))).hang_up()
            else:
                count = finished + 1
                self.until(lambda: len(self.backend.decodes) >= count, 'a decode to finish')
                self.backend.decodes[finished].finish.set()
                finished += 1
        self.backend.finish_all()
        for thread in threads:
            thread.join(WAIT)
        self.until_queue(0, 0)
        self.assertEqual([answers.get(i, (None,))[0] for i in range(len(listening))],
                         [200] * len(listening), 'a client that listened got no text')
        self.assertLessEqual(self.backend.most, 2, 'more decodes at once than allowed')
        self.assertLess(len(self.backend.decodes), len(kinds),
                        'nobody left the queue: the test shows nothing')
        self.assertEqual(self.client(name='control').answer()[0], 200)

    def test_forty_clients_with_a_backend_that_goes_on(self):
        self.many(stops=False)

    def test_forty_clients_with_a_backend_that_stops(self):
        self.many(stops=True)


class AccountingTest(HangUpCase):
    def serve_with_a_key(self, backend, **settings):
        db = os.path.join(self.tmp.name, 'keys.db')
        self.key = keys.KeyStore(db, create=True).issue(('test', 'someone'), 'hang-up')
        self.db = db
        self.serve(backend, key_db=db, **settings)

    def usage(self):
        db = sqlite3.connect(self.db)
        try:
            return db.execute('SELECT requests, successes, busy, invalid, audio_s > 0, '
                              'decode_s > 0 FROM usage_daily').fetchall()
        finally:
            db.close()

    def test_a_request_that_waited_is_booked_once_without_audio(self):
        self.serve_with_a_key(StandIn())
        with_key = {'key': self.key}
        first = self.decoding('first', **with_key)
        self.waiting('gone', **with_key).hang_up()
        self.until(lambda: self.usage() == [(1, 0, 1, 0, 0, 0)], 'the hang-up to be booked')
        self.backend.finish_all()
        self.assertEqual(first.answer()[0], 200)
        self.until(lambda: self.usage() == [(2, 1, 1, 0, 1, 1)], 'the answer to be booked')

    def test_a_decode_that_went_to_its_end_for_nobody_is_booked_with_its_audio(self):
        self.serve_with_a_key(StandIn())
        self.decoding('gone', key=self.key).hang_up()
        self.waiting('also-gone', key=self.key).hang_up()
        self.until_queue(1, 0)
        self.backend.finish_all()
        self.until(lambda: self.usage() == [(2, 0, 2, 0, 1, 1)], 'both to be booked')

    def test_a_recording_that_was_not_decoded_uses_up_no_quota(self):
        # Room for two recordings a day (0.2 s each, a little over 0.2 with the WAV header).
        self.serve_with_a_key(StandIn(), daily_audio_seconds=1)
        room = int(1 / limits.audio_seconds(silence()))
        first = self.decoding('first', key=self.key)
        for i in range(room + 2):       # more than the day has room for: each gives its share back
            self.waiting('gone-%d' % i, key=self.key).hang_up()
            self.until_queue(1, 0)
        self.backend.finish_all()
        self.assertEqual(first.answer()[0], 200)
        for i in range(room - 1):
            self.assertEqual(self.client(key=self.key).answer()[0], 200)
        self.assertEqual(self.client(key=self.key).answer()[0], 429)     # control: a quota is on

    def test_a_key_that_is_revoked_during_a_slow_upload(self):
        # #370: only a request that waited in the queue asked for its key again
        with mock.patch.object(gateway_app, 'ASK_AGAIN_S', 0.05):
            self.serve_with_a_key(StandIn(at_once=True))
            self.assertEqual(self.client(key=self.key).answer()[0], 200)        # the key is in the cache now
            whole = request_bytes(key=self.key)
            with socket.create_connection(('127.0.0.1', self.port), timeout=WAIT) as slow:
                slow.sendall(whole[:-1000])
                time.sleep(0.2)
                store = keys.KeyStore(self.db)          # another process: the service or keyctl
                store.revoke(store.list()[0].id)
                slow.sendall(whole[-1000:])
                self.assertIn(b' 401 ', slow.recv(65536).split(b'\r\n')[0])
        self.assertEqual(len(self.backend.decodes), 1, 'nothing was decoded for it')


class RealBackendsTest(HangUpCase):
    """What the two HTTP backends do to their upstream, over a real socket."""

    def upstream(self):
        """A server that takes one request and tells when its caller hangs up."""
        self.asked, self.hung_up, self.reply = (threading.Event() for _ in range(3))
        listener = socket.create_server(('127.0.0.1', 0))
        listener.settimeout(WAIT)
        self.addCleanup(listener.close)

        def run():
            sock, _ = listener.accept()
            with sock:
                sock.settimeout(WAIT)
                data = b''
                while b'\r\n\r\n' not in data:
                    data += sock.recv(65536)
                head, _, body = data.partition(b'\r\n\r\n')
                length = next(int(line.split(b':')[1]) for line in head.lower().split(b'\r\n')
                              if line.startswith(b'content-length'))
                while len(body) < length:
                    body += sock.recv(65536)
                self.asked.set()
                sock.settimeout(0.01)
                while not self.reply.is_set():
                    try:
                        if sock.recv(1) == b'':
                            self.hung_up.set()
                            return
                    except TimeoutError:
                        pass
                    except OSError:
                        self.hung_up.set()
                        return
                sock.settimeout(WAIT)
                sock.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n'
                             b'Content-Length: 13\r\nConnection: close\r\n\r\n{"text": "x"}')
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, WAIT)
        self.addCleanup(self.reply.set)
        return 'http://127.0.0.1:%d' % listener.getsockname()[1]

    def test_localai_is_hung_up_on(self):
        self.serve(backends.LocalAIBackend(self.upstream(), default_model='m'))
        client = self.client()
        self.assertTrue(self.asked.wait(WAIT))
        client.hang_up()
        self.assertTrue(self.hung_up.wait(WAIT), 'LocalAI was left decoding for nobody')
        self.until_queue(0, 0)

    def refunds(self):
        """The seconds that are given back to a daily quota from now on."""
        found, real = [], limits.Quota.refund

        def refund(quota, key, seconds, day=None):
            found.append(seconds)
            return real(quota, key, seconds, day)
        patch = mock.patch.object(limits.Quota, 'refund', refund)
        patch.start()
        self.addCleanup(patch.stop)
        return found

    def test_a_hang_up_during_the_connection_uses_up_no_quota(self):
        # #370: nothing has been sent, so nothing is decoded
        connecting = threading.Event()

        class NoAnswer(httpcore.AsyncNetworkBackend):
            """A host that does not answer: the connection is never made."""

            async def connect_tcp(self, *args, **kwargs):
                connecting.set()
                await asyncio.sleep(WAIT * 6)

        class Backend(backends.LocalAIBackend):
            def _client(self, timeout=None):
                client = super()._client(timeout)
                client._transport._pool._network_backend = NoAnswer()
                return client
        found = self.refunds()
        self.serve(Backend('http://127.0.0.1:9', default_model='m'), daily_audio_seconds=60)
        client = self.client()
        self.assertTrue(connecting.wait(WAIT))
        client.hang_up()
        self.until_queue(0, 0)
        self.until(lambda: found == [limits.audio_seconds(silence())], 'the seconds to be given back')

    def test_a_hang_up_after_the_sending_is_charged(self):
        found = self.refunds()
        self.serve(backends.LocalAIBackend(self.upstream(), default_model='m'), daily_audio_seconds=60)
        client = self.client()
        self.assertTrue(self.asked.wait(WAIT))
        client.hang_up()
        self.assertTrue(self.hung_up.wait(WAIT))
        self.until_queue(0, 0)
        self.assertEqual(found, [])

    def test_speaches_is_waited_for(self):
        self.serve(backends.SpeachesBackend(self.upstream(), default_model='m'))
        client = self.client()
        self.assertTrue(self.asked.wait(WAIT))
        client.hang_up()
        # a waiter that hangs up later and is gone from the queue: the first hang-up was seen too
        waiter = self.client()
        self.until_queue(1, 1)
        waiter.hang_up()
        self.until_queue(1, 0)
        self.assertFalse(self.hung_up.is_set(), 'its decode cannot be stopped, only lost sight of')
        self.reply.set()
        self.until_queue(0, 0)


class HealthBesideADecodeTest(HangUpCase):
    """The app asks /health while it waits for its text, and takes a server that needs 2 s for one
    that is gone (src/whisperwriter/api_watch.py)."""

    def health(self):
        with socket.create_connection(('127.0.0.1', self.port), timeout=WAIT) as sock:
            sock.sendall(b'GET /health HTTP/1.1\r\nHost: test\r\nConnection: close\r\n\r\n')
            data = b''
            while chunk := sock.recv(65536):
                data += chunk
        head, _, body = data.partition(b'\r\n\r\n')
        return int(head.split()[1]), json.loads(body)

    def test_it_answers_while_a_decode_runs_and_needs_no_key(self):
        db = os.path.join(self.tmp.name, 'keys.db')
        key = keys.KeyStore(db, create=True).issue(('test', 'someone'), 'health')
        self.serve(StandIn(), key_db=db)
        self.decoding('long', key=key)
        self.waiting('behind-it', key=key)
        status, body = self.health()
        self.assertEqual((status, body['status'], body['ready']), (200, 'ok', True))
        self.assertIn('version', body)
        self.assertEqual((self.queue.running, self.queue.waiting), (1, 1))

    def test_a_backend_that_says_nothing_does_not_hold_it_up(self):
        silent = socket.create_server(('127.0.0.1', 0))     # takes connections, answers nothing
        self.addCleanup(silent.close)
        self.serve(backends.SpeachesBackend('http://127.0.0.1:%d' % silent.getsockname()[1]))
        status, body = self.health()
        self.assertEqual((status, body['ready'], body['quick']), (200, False, True))
        self.assertLessEqual(backends.READY_TIMEOUT_S, 1.0, 'the app gives a ping 2 s in all')


@unittest.skipIf(MISSING, MISSING)
class CallerTest(unittest.IsolatedAsyncioTestCase):
    """limits.Caller with the queue, at the moments that sockets cannot be made to hit."""

    def setUp(self):
        self.gone = asyncio.Event()

    async def receive(self):
        await self.gone.wait()
        return {'type': 'http.disconnect'}

    async def one(self, queue, entered=None):
        async with limits.Caller(self.receive):
            async with queue:
                if entered is not None:
                    entered.append(True)
                await asyncio.sleep(3600)

    async def assert_free(self, queue):
        self.assertEqual((queue.running, queue.waiting), (0, 0))
        async with asyncio.timeout(WAIT):
            async with queue:
                self.assertEqual(queue.running, 1)
        self.assertEqual(queue.running, 0)

    async def test_gone_in_the_same_turn_in_which_the_place_comes_free(self):
        for hang_up_first in (True, False):
            with self.subTest(hang_up_first=hang_up_first):
                self.gone.clear()
                queue = limits.DecodeQueue(1, 8, WAIT)
                parked = asyncio.Event()
                queue.on_wait = parked.set
                await queue.__aenter__()
                task = asyncio.create_task(self.one(queue))
                await asyncio.wait_for(parked.wait(), WAIT)
                if hang_up_first:
                    self.gone.set()
                    await queue.__aexit__(None, None, None)
                else:
                    await queue.__aexit__(None, None, None)
                    self.gone.set()
                with self.assertRaises(limits.ClientGone):
                    await asyncio.wait_for(task, WAIT)
                await self.assert_free(queue)

    async def test_cancelled_after_any_number_of_turns_leaves_no_place_taken(self):
        # The task is cancelled from outside after 0, 1, 2 ... turns of the loop: before it has the
        # place, as it gets it, and after. It stays a cancellation, and the place comes back.
        entered = []
        for turns in range(8):
            queue = limits.DecodeQueue(1, 8, WAIT)
            task = asyncio.create_task(self.one(queue, entered))
            for _ in range(turns):
                await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await self.assert_free(queue)
        self.assertTrue(entered, 'no round got as far as the place')
        self.assertLess(len(entered), 8, 'no round was cancelled before the place')

    async def test_a_client_that_is_gone_already_gets_no_place(self):
        self.gone.set()
        queue = limits.DecodeQueue(1, 8, WAIT)
        entered = []
        with self.assertRaises(limits.ClientGone):
            await self.one(queue, entered)
        self.assertEqual(entered, [])
        await self.assert_free(queue)

    async def test_held_the_block_goes_on_to_its_end_and_knows(self):
        async with limits.Caller(self.receive) as caller:
            caller.hold()
            self.assertFalse(caller.gone)
            self.gone.set()
            for _ in range(5):
                await asyncio.sleep(0)
            self.assertTrue(caller.gone)

    async def test_a_queue_timeout_is_still_a_queue_timeout(self):
        queue = limits.DecodeQueue(1, 8, 0.01)
        async with queue:
            with self.assertRaises(limits.QueueFull):
                await self.one(queue)
        await self.assert_free(queue)


if __name__ == '__main__':
    unittest.main()
