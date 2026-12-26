# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""What the program sends to whisper-server, against what our build of it takes (patches 0017 and 0020).

Both sides are read: the ranges from the patches, the values from the program's own functions, with the smallest and
the largest value that the settings allow. So neither side can change alone.
"""
import copy
import http.server
import json
import math
import os
import re
import sys
import threading
import types
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import config_models, whisper_stream_wcpp, whispercpp_backend  # noqa: E402

PATCHES = os.path.join(REPO, 'packaging', 'whisper.cpp', 'patches')
N_AUDIO_CTX = 1500      # of every Whisper model
WORDS = {'INT_MAX': 2**31 - 1, 'FLT_MAX': 3.4028234663852886e38, '-FLT_MAX': -3.4028234663852886e38, 'n_audio_ctx': N_AUDIO_CTX}
# fields that carry no number
TEXTS = {'response_format', 'language', 'prompt'}
SWITCHES = {'no_timestamps', 'suppress_nst', 'carry_initial_prompt', 'vad', 'no_language_probabilities'}


def added(start):
    """The lines that the patch whose name begins with `start` adds."""
    name, = [n for n in os.listdir(PATCHES) if n.startswith(start)]
    with open(os.path.join(PATCHES, name), encoding='utf-8') as f:
        return ''.join(line[1:] for line in f if line.startswith('+') and not line.startswith('+++'))


def ranges():
    """{field: (type, lowest, highest)} of patch 0020."""
    found = re.findall(r'get_number\(req, "(\w+)",\s*params\.\w+,\s*(whole|real),\s*([^,]+), ([^)]+)\);', added('0020-'))
    return {name: (kind, *(float(WORDS.get(x, x)) for x in (low, high))) for name, kind, low, high in found}


def options(temperature=0.0, hotwords=(), before=True, vad=True):
    config = config_models.Config().model_dump()['model_options']
    config['common'].update(temperature=temperature, hotwords=list(hotwords))
    config['local'].update(condition_on_previous_text=before, vad_filter=vad)
    config['whispercpp'].update(server_path=__file__, model_path=__file__, vad_model_path=__file__)
    return whispercpp_backend.parse_options(config)


def temperature_limits():
    """The smallest and the largest temperature that the settings take, page or file."""
    low, high = 0.0, 1.0
    default = config_models.Config().model_dump()

    def taken(value):
        config = copy.deepcopy(default)
        config['model_options']['common']['temperature'] = value
        return not any(path == 'model_options.common.temperature' for path, _ in config_models.problems(config))
    assert taken(low) and taken(high)
    for wrong in (math.nextafter(low, -1), math.nextafter(high, 2), math.nan, math.inf, -math.inf):
        assert not taken(wrong), wrong
    return -low, low, high


class WhatWeSendIsTaken(unittest.TestCase):
    def requests(self):
        """The fields of every kind of request, at the ends of what the settings allow."""
        for temperature in (*temperature_limits(), 0.004, 0.999, 1 - 1e-12):
            for hotwords, tokens in (((), 0), (('a',), 1), (('a' * 5000,), 223), (('a' * 5000,), 100000)):
                for before in (True, False):
                    for vad in (True, False):
                        opts = options(temperature, hotwords, before, vad)
                        for kind in (whispercpp_backend.RESPONSE_TEXT, whispercpp_backend.RESPONSE_VERBOSE_JSON):
                            yield whispercpp_backend.build_request_fields(opts, tokens, kind)
        asked = []
        server = types.SimpleNamespace(
            infer=lambda fields, wav: asked.append(fields),
            logs=types.SimpleNamespace(mark=lambda: 0, wait_for=lambda *_: None))
        whispercpp_backend.PromptTokenProbe(server).count('a', 'zh')
        yield asked[0]

    def test_every_number_is_inside_its_range(self):
        limits, seen = ranges(), {}
        self.assertGreater(len(limits), 15)
        for fields in self.requests():
            for name, value in fields:
                if name in TEXTS:
                    continue
                if name in SWITCHES:
                    self.assertIn(value, ('true', 'false'), name)
                    continue
                self.assertIn(name, limits, f'{name} is sent, and patch 0020 has no range for it')
                kind, low, high = limits[name]
                # the server reads a whole number or a float of 32 bits
                number = int(value) if kind == 'whole' else float(np.float32(value))
                self.assertTrue(low <= number <= high, f'{name}={value} is outside {low} to {high}')
                if name == 'temperature_inc':
                    self.assertTrue(number == 0 or number >= float(np.float32(0.01)), value)
                seen.setdefault(name, set()).add(number)
        # the ends were really reached
        self.assertEqual((min(seen['temperature']), max(seen['temperature'])), (0.0, 1.0))
        self.assertEqual((min(seen['max_context']), max(seen['max_context'])), (0, 224))
        self.assertEqual(seen['temperature_inc'], {0.0, float(np.float32(0.2))})
        self.assertEqual({n for n in seen if n.startswith('vad_')}, {name for name, _ in whispercpp_backend.VAD_FIELDS})

    def test_a_number_outside_would_be_found(self):
        """The control of the test above."""
        with mock.patch.object(whispercpp_backend, 'VAD_FIELDS', (('vad_speech_pad_ms', '60001'),)):
            with self.assertRaisesRegex(AssertionError, 'vad_speech_pad_ms=60001 is outside'):
                self.test_every_number_is_inside_its_range()

    def test_no_field_is_sent_that_the_server_refuses(self):
        refused = re.search(r'for \(const char \* name : \{ ([^}]+) \}\)', added('0020-'))[1]
        refused = set(re.findall(r'"(\w+)"', refused))
        self.assertEqual(refused, {'diarize', 'tinydiarize', 'debug_mode'})
        for fields in self.requests():
            self.assertFalse(refused & {name for name, _ in fields})


class WhoAsks(unittest.TestCase):
    """Patch 0017 answers a request that names this computer and has no header of a browser."""

    def setUp(self):
        self.seen = seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self):
                seen.append((self.command, self.path, self.headers))
                self.rfile.read(int(self.headers.get('Content-Length') or 0))
                body = json.dumps({'status': 'ok', 'take': 1}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = answer

            def log_message(self, *_):
                pass
        self.http = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def test_every_request_names_this_computer(self):
        server = whispercpp_backend.WhisperCppServer(options())
        server.port = self.http.server_port
        server.proc = types.SimpleNamespace(poll=lambda: None, returncode=None)
        server.infer([('language', 'zh')], b'')
        server.stream_info()
        server._wait_ready(0)
        worker = whisper_stream_wcpp.ServerPreviewWorker(types.SimpleNamespace(server=server, stream_ending=None), lambda *_: None)
        worker.close(wait_s=10)
        for route in ('begin', 'reset', 'feed?take=1', 'cancel?take=1'):
            worker._post(route)
        paths = {path.partition('?')[0] for _, path, _ in self.seen}
        self.assertEqual(paths, {'/inference', '/health', '/stream/info', '/stream/begin', '/stream/reset', '/stream/feed', '/stream/cancel'})
        for method, path, headers in self.seen:
            self.assertEqual(headers.get_all('Host'), [f'127.0.0.1:{self.http.server_port}'], f'{method} {path}')
            self.assertEqual([h for h in headers if h.lower() == 'origin' or h.lower().startswith('sec-')], [], f'{method} {path}')

    def test_the_server_knows_that_name(self):
        text = added('0017-')
        self.assertIn('std::string("127.0.0.1")', text)
        command = whispercpp_backend.build_server_command(options(), 1234)
        self.assertEqual(command[command.index('--host'):][:4], ['--host', '127.0.0.1', '--port', '1234'])


if __name__ == '__main__':
    unittest.main()
