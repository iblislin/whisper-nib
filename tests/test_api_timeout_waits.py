# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
API mode does not send a recording again at once to a server that is only slow (#357).

The openai library sends a request again 0.5, 1 and 2 seconds after a timeout. The server may still
be working on the one before, so a busy server got the same recording up to four times. The further
tries exist for a tunnel that hangs (a new request goes over a new connection), so some must stay.

`transcribe_api` runs with the REAL openai library over a stand-in transport, so an update of the
library that moves the method the waits hang on fails here. The clock is the test's: a timeout and a
sleep only move it.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_api_timeout_waits -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

import httpx
import numpy as np
import openai

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import error_log, server_version  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

SERVER = 'https://whisper.example.com/v1'
HANGS, BUSY, REFUSED, OK = 'hangs', 'busy', 'refused', 'ok'


class WaitsCase(unittest.TestCase):
    def setUp(self):
        server_version.reset()
        self.addCleanup(server_version.reset)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['model_options']['api'].update(model='whisper-1', base_url=SERVER)
        self.now = 0.0
        self.sent = []          # when each request went out
        self.limits = []        # its limits: connect, read, write, pool
        self.sizes = []         # the length of its body
        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'console_print', lambda m: None),
                      mock.patch.object(tr.credentials, 'effective_key',
                                        return_value=('dummy-key-for-tests', 'file')),
                      mock.patch('time.sleep', self.pass_time)):
            patch.start()
            self.addCleanup(patch.stop)

    def pass_time(self, seconds):
        self.now += seconds

    def dictate(self, seconds, *replies):
        """transcribe_api of `seconds` of silence; the n-th request meets the n-th reply, and the
        last reply stays."""
        def handler(request):
            reply = replies[min(len(self.sent), len(replies) - 1)]
            self.sent.append(self.now)
            self.limits.append(request.extensions['timeout'])
            self.sizes.append(len(request.read()))
            if reply == HANGS:
                self.now += request.extensions['timeout']['read']
                raise httpx.ReadTimeout('no answer', request=request)
            if reply == REFUSED:
                raise httpx.ConnectError('refused', request=request)
            if reply == BUSY:
                return httpx.Response(503, headers={'Retry-After': '5'}, json={})
            return httpx.Response(200, json={'text': 'the text'})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        with mock.patch.object(tr, '_proxy_options', lambda base_url: {'http_client': client}):
            return tr.transcribe_api(np.zeros(int(seconds * 16000), dtype=np.int16))


class AfterATimeoutTest(WaitsCase):
    def test_it_waits_5_and_then_10_seconds_and_gives_up_after_60(self):
        with self.assertRaises(openai.APITimeoutError) as caught:
            self.dictate(4, HANGS)
        self.assertEqual(self.sent, [0, 20, 45])
        self.assertEqual(self.now, 60)
        self.assertTrue(error_log._is_network(caught.exception), 'the user is told another cause')

    def test_a_tunnel_that_hangs_once_or_twice_is_survived(self):
        for hangs, at in ((1, [0, 20]), (2, [0, 20, 45])):
            with self.subTest(hangs=hangs):
                self.now, self.sent, self.sizes = 0.0, [], []
                self.assertEqual(self.dictate(4, *[HANGS] * hangs, OK), 'the text')
                self.assertEqual(self.sent, at)
                self.assertEqual(len(set(self.sizes)), 1, 'the recording was not sent whole again')
                self.assertGreater(self.sizes[0], 4 * 32000)

    def test_a_long_recording_gets_its_own_length_and_its_total_is_bounded(self):
        for seconds, read, sent, total in ((15, 15, [0, 20, 45], 60),
                                           (30, 30, [0, 35, 75], 105),
                                           (60, 60, [0, 65], 125),
                                           (120, 120, [0, 125], 245),
                                           (600, 120, [0, 125], 245)):
            with self.subTest(seconds=seconds):
                self.now, self.sent, self.limits = 0.0, [], []
                with self.assertRaises(openai.APITimeoutError):
                    self.dictate(seconds, HANGS)
                self.assertEqual((self.sent, self.now), (sent, total))
                self.assertEqual({limit['read'] for limit in self.limits}, {read})
                self.assertEqual({limit['connect'] for limit in self.limits}, {2})
                self.assertEqual({limit['write'] for limit in self.limits}, {15})


class EverythingElseTest(WaitsCase):
    def test_a_503_waits_as_long_as_the_server_says(self):
        self.assertEqual(self.dictate(4, BUSY, BUSY, OK), 'the text')
        self.assertEqual(self.sent, [0, 5, 10])

    def test_a_503_four_times_is_the_error(self):
        with self.assertRaises(openai.InternalServerError):
            self.dictate(4, BUSY)
        self.assertEqual(self.sent, [0, 5, 10, 15])

    def test_a_refused_connection_is_tried_again_soon(self):
        with self.assertRaises(openai.APIConnectionError):
            self.dictate(4, REFUSED)
        self.assertEqual(len(self.sent), 4)
        self.assertLessEqual(self.now, 3.5)

    def test_a_timeout_and_then_a_503(self):
        self.assertEqual(self.dictate(4, HANGS, BUSY, OK), 'the text')
        self.assertEqual(self.sent, [0, 20, 25])


if __name__ == '__main__':
    unittest.main()
