# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""What the program sends to whisper-server, against what our build of it takes (patches 0033 and 0036).

Both sides are read: the ranges from the patches, the values from the program's own functions, with the smallest and
the largest value that the settings allow. So neither side can change alone.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import copy
import http.server
import json
import math
import re
import threading
import types
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import config_models, own_server, whisper_stream_wcpp, whispercpp_backend  # noqa: E402

PATCHES = os.path.join(REPO, 'packaging', 'whisper.cpp', 'patches')
N_AUDIO_CTX = 1500      # of every Whisper model
WORDS = {'INT_MAX': 2**31 - 1, 'FLT_MAX': 3.4028234663852886e38, '-FLT_MAX': -3.4028234663852886e38, 'n_audio_ctx': N_AUDIO_CTX}
# fields that carry no number
TEXTS = {'response_format', 'language', 'prompt', 'start_prompt'}
SWITCHES = {'no_timestamps', 'suppress_nst', 'carry_initial_prompt', 'vad', 'no_language_probabilities'}


def added(start):
    """The lines that the patch whose name begins with `start` adds."""
    name, = [n for n in os.listdir(PATCHES) if n.startswith(start)]
    with open(os.path.join(PATCHES, name), encoding='utf-8') as f:
        return ''.join(line[1:] for line in f if line.startswith('+') and not line.startswith('+++'))


def ranges():
    """{field: (type, lowest, highest)} of patch 0036."""
    found = re.findall(r'get_number\(req, "(\w+)",\s*params\.\w+,\s*(whole|real),\s*([^,]+), ([^)]+)\);', added('0036-'))
    return {name: (kind, *(float(WORDS.get(x, x)) for x in (low, high))) for name, kind, low, high in found}


def options(temperature=0.0, hotwords=(), before=True, vad=True, initial_prompt=None):
    config = config_models.Config().model_dump()['model_options']
    config['common'].update(temperature=temperature, hotwords=list(hotwords), initial_prompt=initial_prompt)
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
                        for initial in (None, '開頭的話。'):
                            opts = options(temperature, hotwords, before, vad, initial)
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
                self.assertIn(name, limits, f'{name} is sent, and patch 0036 has no range for it')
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

    def test_every_text_is_sent_and_has_a_limit(self):
        """start_prompt (the setting initial_prompt) is sent too; patch 0039 keeps its last 64 KiB like the prompt's."""
        sent = set()
        for fields in self.requests():
            sent |= {name for name, _ in fields if name in TEXTS}
        self.assertEqual(sent, TEXTS)
        text = added('0039-')
        self.assertIn('keep_last_bytes(params.prompt, "prompt", said);', text)
        self.assertIn('keep_last_bytes(params.start_prompt, "start_prompt", said);', text)

    def test_no_field_is_sent_that_the_server_refuses(self):
        refused = re.search(r'for \(const char \* name : \{ ([^}]+) \}\)', added('0036-'))[1]
        refused = set(re.findall(r'"(\w+)"', refused))
        self.assertEqual(refused, {'diarize', 'tinydiarize', 'debug_mode'})
        for fields in self.requests():
            self.assertFalse(refused & {name for name, _ in fields})


class WhoAsks(unittest.TestCase):
    """Patch 0033 answers a request that names this computer and has no header of a browser."""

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
        server.proc = types.SimpleNamespace(pid=os.getpid(), poll=lambda: None, returncode=None)
        server._own = own_server.OwnServer(server.proc)     # (this process answers, #425)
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
        # patch 0037 refuses a body without Content-Length, or with Transfer-Encoding (411)
        posts = [(path, headers) for method, path, headers in self.seen if method == 'POST']
        self.assertGreaterEqual(len(posts), 5)
        for path, headers in posts:
            self.assertEqual(len(headers.get_all('Content-Length') or []), 1, path)
            self.assertIsNone(headers.get('Transfer-Encoding'), path)

    def test_a_long_word_list_keeps_what_the_decoder_uses(self):
        """The program sends the whole word list as the prompt; the settings have no limit for it. Patch 0037 keeps
        its last 64 KiB, cut at the start of a character. The decoder takes only the last 223 tokens (with
        carry_initial_prompt; 224 with the marker without it): those are the same in the whole list and in its end."""
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_whispercpp_tokens import bundled_vocabulary
        from whispernib import whispercpp_tokens
        text = added('0037-')
        self.assertIn('params.prompt.erase(0, cut);', text)
        self.assertNotIn('is too long', text)
        words = [f'專名{i:05d}號碼' for i in range(5000)]       # 94,998 bytes; the cut falls inside a character
        fields = whispercpp_backend.build_request_fields(options(hotwords=words), None, whispercpp_backend.RESPONSE_TEXT)
        prompt, = [v for k, v in fields if k == 'prompt']
        data = prompt.encode()
        self.assertGreater(len(data), 65536, 'the program sends it whole')
        cut = len(data) - 65536
        self.assertEqual(data[cut] & 0xC0, 0x80, 'control: the cut falls inside a character')
        while data[cut] & 0xC0 == 0x80:
            cut += 1
        kept = data[cut:].decode()
        vocabulary = bundled_vocabulary()
        whole, end = whispercpp_tokens.tokenize(vocabulary, prompt), whispercpp_tokens.tokenize(vocabulary, kept)
        self.assertGreater(len(end), 224 * 4)
        self.assertEqual(whole[-224:], end[-224:])
        # whatever the text: 224 tokens never need 64 KiB, so the kept end holds all that the decoder takes
        self.assertLess(224 * vocabulary.longest, 65536)

    def test_the_longest_take_fits_the_body_limit(self):
        """A take of 24 h, the most patch 0037 reads, is a body inside its limit, with the longest prompt."""
        text = added('0037-')
        self.assertIn('MAX_REQUEST_SAMPLES = (size_t) 24*3600*WHISPER_SAMPLE_RATE;', text)
        samples = 24 * 3600 * 16000
        self.assertIn('MAX_REQUEST_BODY    = MAX_REQUEST_SAMPLES*sizeof(int16_t) + 1024*1024;', text)
        self.assertIn('MAX_PROMPT_BYTES    = 64*1024;', text)
        limit = samples * 2 + 1024 * 1024
        # the WAV is 44 bytes of header and 2 bytes for each sample
        for n in (1, 16000, 160001):
            self.assertEqual(len(whispercpp_backend.wav_bytes(np.zeros(n, dtype=np.int16), 16000)), 44 + 2 * n)
        # what is not the sound, with the most fields and the longest prompt the program sends
        longest = max((whispercpp_backend.build_request_fields(options(0.5, ('a' * 5000,), True, True), tokens, kind)
                       for tokens in (0, 223) for kind in (whispercpp_backend.RESPONSE_TEXT, whispercpp_backend.RESPONSE_VERBOSE_JSON)),
                      key=lambda fields: len(whispercpp_backend.encode_multipart(fields, b'')[0]))
        rest = len(whispercpp_backend.encode_multipart(longest, b'')[0])
        self.assertTrue(all(len(v.encode()) <= 64 * 1024 for k, v in longest if k == 'prompt'))
        self.assertLess(44 + 2 * samples + rest, limit)
        self.assertGreater(44 + 2 * (samples + 1024 * 1024) + rest, limit, 'control: the limit is near 24 h, not far above it')

    def test_the_server_knows_that_name(self):
        text = added('0033-')
        self.assertIn('std::string("127.0.0.1")', text)
        command = whispercpp_backend.build_server_command(options(), 1234)
        self.assertEqual(command[command.index('--host'):][:4], ['--host', '127.0.0.1', '--port', '1234'])


if __name__ == '__main__':
    unittest.main()
