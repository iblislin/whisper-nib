# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""API test of the whisper.cpp fork's server, above all of its /stream routes (#208, patch 0015), against a real model.

  wcpp_server_test.py --server BIN --model r6.bin --adapter r6-adapter.gguf --wrong-adapter other.gguf
                      --clip speech.wav [--vad silero.bin] [--alloc-failures] [--only CASE] [--logs DIR] [--extra ...]

--clip       16 kHz mono 16 bit speech, at least 12 s; it is not printed
--alloc-failures   also start with memory running out at each large allocation in turn, and let whisper_full fail to
                   enlarge its KV cache (patch 0014) (Linux, the CPU backend, needs cc): a small LD_PRELOAD library
                   does it, the server has no test hook. It never fills a GPU
--only       one case; "kv_growth" needs no fork, so it also shows the crash of a stock server
--kv-min, --alloc-min   the sizes in bytes that count as the KV cache for the beam and as a large allocation. The
                   defaults fit large-v3-turbo; a tiny model (tiny_model.py) needs smaller ones
--extra      more server options, last on the line (e.g. --extra -ng)

Exit 0 only if every check passed. Run by hand before a release with a real model, like
`whisper-stream-decode --api-test`. tools/native-sanitizers.sh runs it in CI with a tiny one, on builds with
-fsanitize=address,undefined and thread (slower: --slow, --settle); their reports go to the server's log, which
the last check reads.
"""
import argparse
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
import tiny_model  # noqa: E402
from wcpp_server import FIELDS, SAMPLE_RATE, Server, multipart, read_audio, tokens_of, wav_bytes  # noqa: E402

from whispernib import whispercpp_tokens  # noqa: E402

# the texts of the "tokens" case with the ids of the model's tokenizer, and that tokenizer
TOKEN_TABLE = os.path.join(REPO, 'tests', 'fixtures', 'whispercpp_token_ids.json')
TOKENIZER = os.path.join(REPO, 'assets', 'whisper-tokenizer.json')
_TOO_LONG = re.compile(r'initial prompt is too long \((\d+) tokens\)')


def model_with_the_vocabulary(source, out):
    """A copy of the ggml file `source` that has the vocabulary of TOKENIZER: the tiny model's own (and so
    its single bytes) is not the one of a real model."""
    with open(TOKENIZER, encoding='utf-8') as f:
        vocab = json.load(f)['model']['vocab']
    # GPT-2 writes every byte as a visible character
    printable = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
    others = [b for b in range(256) if b not in printable]
    decode = {chr(b): b for b in printable} | {chr(256 + i): b for i, b in enumerate(others)}
    words = [bytes(decode[c] for c in token) for token, _ in sorted(vocab.items(), key=lambda kv: kv[1])]
    with open(source, 'rb') as f:
        data = f.read()
    n_mel, n_fft = struct.unpack_from('<ii', data, 48)      # after the magic and 11 hyper-parameters
    start = 56 + 4 * n_mel * n_fft
    count, = struct.unpack_from('<i', data, start)
    end = start + 4
    for _ in range(count):
        end += 4 + struct.unpack_from('<I', data, end)[0]
    block = struct.pack('<i', len(words)) + b''.join(struct.pack('<I', len(w)) + w for w in words)
    with open(out, 'wb') as f:
        f.write(data[:start] + block + data[end:])


def silent_flac(seconds, channels=1, says=None):
    """A FLAC file of silence at 16 kHz, a few bytes for each 2 s. `says`: the length in its header, in seconds."""
    def crc(data, bits, poly):
        value, top = 0, 1 << (bits - 1)
        for byte in data:
            value ^= byte << (bits - 8)
            for _ in range(8):
                value = ((value << 1) ^ poly if value & top else value << 1) & ((1 << bits) - 1)
        return value.to_bytes(bits // 8, 'big')
    block, total = 32000, seconds * SAMPLE_RATE
    length = total if says is None else says * SAMPLE_RATE
    info = struct.pack('>HH', block, block) + bytes(6) \
        + (SAMPLE_RATE << 44 | (channels - 1) << 41 | 15 << 36 | length).to_bytes(8, 'big') + bytes(16)
    out = [b'fLaC', bytes([0x80, 0, 0, len(info)]), info]
    for i in range(0, total, block):
        # sync, fixed blocks; the size follows in 16 bits, 16 kHz; the channels, 16 bit; the number of the frame
        head = b'\xff\xf8\x75' + bytes([(channels - 1) << 4 | 8, i // block]) + struct.pack('>H', min(block, total - i) - 1)
        frame = head + crc(head, 8, 0x07) + b'\0\0\0' * channels        # one constant value each
        out.append(frame + crc(frame, 16, 0x8005))
    return b''.join(out)


STEPS = ['model', 'inference', 'adapter', 'stream', 'buffers', 'warmup']
START = [f'{what} {step}' for step in STEPS for what in ('allocating', 'allocated')] + ['ready']
ERR_MEMORY, ERR_ADAPTER = -4, -7
MAX_FEED = 60 * SAMPLE_RATE * 2
CASES = ('off', 'tokens', 'program', 'files', 'fields', 'char_probs', 'long_log', 'start_prompt', 'detection', 'windows',
         'threads', 'signals', 'api', 'bad_adapter', 'kv_growth', 'alloc_failures')
NO_VAD = [(k, v) for k, v in FIELDS if not k.startswith('vad')] + [('vad', 'false')]

# From the Nth on (counted from 1), fails every allocation of at least FAIL_MIN bytes that ggml's CPU backend makes
# (posix_memalign), as a full memory does: ggml tries a compute buffer again after one failure. With FAIL_FOR=K only
# K of them fail, with FAIL_AT=0 none: it only counts. The count goes to FAIL_LOG.
SHIM = r'''
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
static atomic_int n;
int posix_memalign(void ** p, size_t align, size_t size) {
    static int (*real)(void **, size_t, size_t);
    if (!real) real = (int (*)(void **, size_t, size_t)) dlsym(RTLD_NEXT, "posix_memalign");
    if (size >= (size_t) atol(getenv("FAIL_MIN"))) {
        const int i = atomic_fetch_add(&n, 1) + 1;
        FILE * f = fopen(getenv("FAIL_LOG"), "a");
        if (f) { fprintf(f, "%d %zu\n", i, size); fclose(f); }
        const int at = atoi(getenv("FAIL_AT")), k = atoi(getenv("FAIL_FOR"));
        if (at > 0 && i >= at && (k == 0 || i < at + k)) return ENOMEM;
    }
    return real(p, align, size);
}
'''
# While the file NO_THREADS is there, every second std::thread that is made fails as when the system gives no more (EAGAIN).
# Only those: ggml makes its own, and OpenMP too, and both end the process when they get none.
THREADS_SHIM = r'''
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static atomic_int n;
int pthread_create(pthread_t * t, const pthread_attr_t * attr, void * (*run)(void *), void * arg) {
    static int (*real)(pthread_t *, const pthread_attr_t *, void * (*)(void *), void *);
    if (!real) real = (int (*)(pthread_t *, const pthread_attr_t *, void * (*)(void *), void *)) dlsym(RTLD_NEXT, "pthread_create");
    Dl_info from;
    if (access(getenv("NO_THREADS"), F_OK) == 0 && dladdr(__builtin_return_address(0), &from) && strstr(from.dli_fname, "libstdc++")
        && atomic_fetch_add(&n, 1) % 2 == 1) return EAGAIN;
    return real(t, attr, run, arg);
}
'''


class Checks:
    def __init__(self):
        self.n = self.failed = self.skipped = 0

    def skip(self, what, why):
        """A part that does not run, with the reason: counted apart, never as passed."""
        self.skipped += 1
        print(f'SKIP {what}: {why}', flush=True)

    def __call__(self, ok, what, got=None):
        self.n += 1
        if not ok:
            self.failed += 1
            print(f'FAIL {what}' + (f': got {got!r}' if got is not None else ''), flush=True)

    def same(self, got, want, what):
        self(got == want, what, got if len(repr(got)) < 400 else f'{len(repr(got))} characters')


class Suite:
    def __init__(self, a, tmp):
        self.a, self.tmp, self.check, self.logs = a, tmp, Checks(), []
        self.clip = read_audio(a.clip)
        if len(self.clip) < 12 * SAMPLE_RATE:
            sys.exit('--clip is shorter than 12 s')
        self.clip = self.clip[:28 * SAMPLE_RATE]
        self.long = np.tile(self.clip, 5)[:58 * SAMPLE_RATE]  # keeps a feed running for many steps
        self.spoken = set()
        self.cancel_ms = self.leave_ms = None
        self.alloc = {}

    def server(self, name, adapter=None, extra=(), model=None, vad=None, **kw):
        log = os.path.join(self.tmp, name + '.log')
        self.logs.append(log)
        return Server(self.a.server, model or self.a.model, log, adapter, vad or self.a.vad, [*extra, *self.a.extra], **kw)

    # -- helpers ------------------------------------------------------------------------------

    def feed(self, s, pcm, take=None, **kw):
        return s.post(f'/stream/feed?take={take or s.take}', pcm.tobytes(), **kw)

    def cancel(self, s, take=None):
        return s.post(f'/stream/cancel?take={take or s.take}')

    def play(self, s, pcm, chunk=SAMPLE_RATE // 2):
        """The whole clip in chunks: [(committed, provisional)] of every step, and the last reply."""
        out, r = [], {}
        for at in range(0, len(pcm), chunk):
            status, r = self.feed(s, pcm[at:at + chunk])
            if status != 200:
                return out, r
            if r['steps']:
                out.append((r['committed'], r['provisional']))
                self.spoken.add(r['committed'] + r['provisional'])
        return out, r

    def running(self, s):
        """A thread that feeds the long body, once it is surely running a step."""
        box, take = {}, s.take

        def go():
            box['reply'] = self.feed(s, self.long, take)
            box['end'] = time.monotonic()
        t = threading.Thread(target=go)
        t.box = box
        t.start()
        time.sleep(self.a.settle)
        self.check(t.is_alive(), 'the long feed is still running (else the case proves nothing)')
        return t

    def quick(self, s, method, path, what, limit=0.5):
        t0 = time.monotonic()
        r = s.request(method, path)
        took = time.monotonic() - t0
        self.check(took < limit * self.a.slow, f'{what} answers at once while a feed runs', round(took, 3))
        return r

    # -- cases --------------------------------------------------------------------------------

    def case_off(self):
        c = self.check
        with self.server('off') as s:
            c(s.up, 'the server starts without --stream-adapter')
            c.same(s.stream_lines(), [], 'no stream lines without --stream-adapter')
            for method, route in [('GET', 'info')] + [('POST', r) for r in ('begin', 'feed', 'cancel', 'reset')]:
                status, r = s.request(method, '/stream/' + route, body=b'\0\0' if method == 'POST' else None)
                c.same((status, r['status']), (503, 'off'), f'{route} without --stream-adapter')
            status, r = s.infer(self.clip, NO_VAD)
            c.same(status, 200, '/inference without --stream-adapter')
            self.want = tokens_of(r)
            c(len(self.want) > 10, 'the clip has speech (control)', len(self.want))
            c('block cache' not in s.log() and 'lora' not in s.log().lower(), 'nothing of the stream was allocated')
            c('kv self size' in s.log(), 'the log does name allocations (control)')
            c.same(s.request('GET', '/nothing')[0], 404, "an unknown path keeps the stock server's answer")
            c.same(s.stop(), 0, 'exit code after SIGTERM')

    def case_tokens(self):
        """The server cuts a prompt into as many tokens as the program counts, which is as many as the
        model's tokenizer makes (patch 0016, #294)."""
        c = self.check
        with open(TOKEN_TABLE, encoding='utf-8') as f:
            cases = json.load(f)['cases']
        model = os.path.join(self.tmp, 'tokens-model.bin')
        model_with_the_vocabulary(self.a.model, model)
        vocabulary = whispercpp_tokens.read_vocabulary(model)
        silence = np.zeros(SAMPLE_RATE, dtype=np.int16)
        with self.server('tokens', model=model) as s:
            c(s.up, 'the server starts with the vocabulary of the tokenizer')
            c('whisper_model_load: prompt tokenizer = bpe' in s.log(), 'the server says how it cuts a prompt')
            asked, wrong = 0, []
            for text, ids in cases:
                want = whispercpp_tokens.count_tokens(vocabulary, text)
                if want != len(ids):
                    wrong.append((text[:40], 'program', want, len(ids)))
                if want < 2:
                    continue        # the server names the count only when max_context=2 has to cut
                before = len(s.log())
                status, _ = s.infer(silence, [('response_format', 'text'), ('language', 'zh'), ('prompt', text),
                                              ('carry_initial_prompt', 'true'), ('max_context', '2'),
                                              ('beam_size', '1'), ('best_of', '1'), ('temperature', '0.00'),
                                              ('temperature_inc', '0.00'), ('vad', 'false')])
                found = _TOO_LONG.search(s.log()[before:])
                got = int(found.group(1)) if status == 200 and found else None
                asked += 1
                if got != want:
                    wrong.append((text[:40], 'server', got, want))
            c(asked > 30, 'prompts were counted by the server', asked)
            c.same(wrong, [], "the server's counts, the program's and the tokenizer's")

    def case_start_prompt(self):
        """The start_prompt field (#315): the first window reads it behind the prompt, no later window does, and
        max_context does not limit it. Without time stamps every window is 30 s long and one segment. The tiny
        model's text is another one for each length of a prompt, so equal tokens mean a prompt of equal length."""
        c = self.check
        pcm = np.resize(self.clip, 40 * SAMPLE_RATE)        # two windows, and more than 5 s in the last one
        words, start = dict(NO_VAD)['prompt'], ' 你好，今天。'
        model = os.path.join(self.tmp, 'start-prompt-model.bin')
        model_with_the_vocabulary(self.a.model, model)      # the tiny model's own lacks single bytes
        vocabulary = whispercpp_tokens.read_vocabulary(model)
        count = lambda text: whispercpp_tokens.count_tokens(vocabulary, text)   # noqa: E731
        only_prompt = str(count(words) + 1)                 # room for the prompt and no text before

        def ask(s, prompt, start=None, **more):
            fields = dict(NO_VAD, no_timestamps='true', prompt=prompt, **more)
            if start is not None:
                fields['start_prompt'] = start
            status, r = s.infer(pcm, list(fields.items()))
            c.same(status, 200, '/inference of 40 s')
            return [x['tokens'] for x in r['segments']]

        with self.server('start-prompt', model=model) as s:
            for room in ('224', only_prompt):
                c.same(ask(s, words, '', max_context=room), ask(s, words, max_context=room),
                       f'an empty field is no field (max_context {room})')
            plain = ask(s, words, max_context=only_prompt)
            both = ask(s, words, start, max_context=only_prompt)
            joined = ask(s, words + start, max_context='224')
            c.same((len(plain), len(both)), (2, 2), 'two windows (control)')
            c(plain[0] != both[0], 'the field changes the first window')
            c.same(both[0], joined[0], 'the first window reads the prompt and then the field, whatever max_context is')
            c.same(both[1], plain[1], 'the second window does not read the field')
            alone, nothing = ask(s, '', start, max_context='0'), ask(s, '', max_context='0')
            c.same(alone[0], ask(s, start, max_context='224')[0], 'the field without a prompt')
            c(alone[0] != nothing[0], 'the field without a prompt changes the first window (control)')
            c.same(alone[1], nothing[1], 'the field without a prompt: not in the second window')
            hot = [ask(s, words, x, temperature='0.60', temperature_inc='0.00') for x in (None, start)]
            c.same(hot[0][0], hot[1][0], 'at temperature 0.6 no window reads it, as with every prompt')
            if self.a.vad:
                heard = ask(s, words, start, max_context=only_prompt, vad='true', vad_threshold='0.0')
                c.same(heard, both, 'with voice detection it is the same')
            before = len(s.log())
            ask(s, words, start * 60, max_context=only_prompt)
            found = re.search(r'start prompt is cut to its last (\d+) of (\d+) tokens', s.log()[before:])
            c.same(found and (int(found[1]), int(found[2])), (223 - count(words), count(start * 60)),
                   'a long one keeps its end, in what the prompt leaves of 223 tokens')

    def case_detection(self):
        """The voice detection gives its model the 64 samples before each window (patch 0028, #306). The synthetic model
        hears a window only by its first samples and those 64, and in this sound only the last 64 of a window are loud."""
        c = self.check
        vad = os.path.join(self.tmp, 'detection-vad.bin')
        tiny_model.write_voice_detection(vad, always=False)
        pcm = np.zeros(6 * SAMPLE_RATE, dtype=np.int16)
        first, last = 50, 130
        for window in range(first, last + 1):
            pcm[512 * window + 448:512 * (window + 1)] = 16000
        with self.server('detection', vad=vad) as s:
            status, _ = s.infer(pcm, [('beam_size', '1'), ('best_of', '1'), ('temperature_inc', '0.00'), ('vad', 'true'),
                                      ('vad_min_silence_duration_ms', '100'), ('vad_speech_pad_ms', '0')])
            c.same(status, 200, '/inference with the voice detection')
            kept = [(float(a), float(b)) for a, b in re.findall(r'Including segment \d+: ([\d.]+) - ([\d.]+)', s.log())]
            c('detected' in s.log() or 'detecting speech' in s.log(), 'the server names what the detection does (control)')
        want = [(512 * (first + 1) / SAMPLE_RATE, 512 * (last + 2) / SAMPLE_RATE)]
        c(len(kept) == 1 and max(abs(x - y) for x, y in zip(kept[0], want[0])) < 0.05,
          'the windows after a loud end are speech', (kept, want))

    def case_windows(self):
        """After the voice detection a window that stops early, or has no end time, is not left 30 s later: the next one
        begins where the text ended (patch 0029, #306)."""
        c = self.check
        vocabulary = tiny_model.read_vocabulary(self.a.model)
        begin = 50364 + (vocabulary[0] >= 51866)        # <|0.00|>
        words = [(t, None) for t in range(6000, 6010)]
        vad = os.path.join(self.tmp, 'windows-vad.bin')
        tiny_model.write_voice_detection(vad, always=True)
        pcm = np.resize(self.clip, 40 * SAMPLE_RATE)
        fields = [(k, {'prompt': '', 'carry_initial_prompt': 'false', 'max_context': '0',
                       'temperature_inc': '0.00'}.get(k, v)) for k, v in FIELDS]
        for name, said, ends in (
                ('early', [(begin, None), *words, (begin + 900, None)], 18.0),
                ('no-end', [(begin, None), *words, (tiny_model.END_OF_TEXT, begin + 1350)], 27.0),
                ('doubtful', [(begin, None), *words, (tiny_model.END_OF_TEXT, begin + 600)], None)):
            model = os.path.join(self.tmp, f'windows-{name}.bin')
            tiny_model.write_model(model, vocabulary, 7, said)
            with self.server('windows-' + name, model=model, vad=vad) as s:
                for detection, want in (('true', [0.0, ends]), ('false', [0.0, 30.0])):
                    status, r = s.infer(pcm, [(k, detection if k == 'vad' else v) for k, v in fields])
                    c.same(status, 200, f'{name}: /inference of 40 s')
                    begins = [round(x['start'], 1) for x in r.get('segments', [])]
                    if want[1] is None:     # an end far from the window's own is not believed: that text has failed
                        c(len(begins) == 2 and begins[1] != 12.0, f'{name}: where the windows begin', begins)
                    else:
                        c.same(begins, want, f'{name}: where the windows begin, detection {detection}')

    def raw(self, s, data, wait=2):
        """What the server sends for the bytes `data` on one connection, until it closes it or `wait` seconds are over."""
        out = b''
        with socket.create_connection(('127.0.0.1', s.port)) as k:
            k.settimeout(wait * self.a.slow)
            k.sendall(data)
            try:
                while part := k.recv(65536):
                    out += part
            except ConnectionResetError:
                pass
            except TimeoutError:
                out += b'(still open)'
        return out

    def case_program(self):
        """The server answers the program on this computer and nobody else (patch 0033)."""
        c = self.check
        form, ctype = multipart([('response_format', 'json'), ('language', 'zh')], wav_bytes(self.clip[:SAMPLE_RATE // 10]))
        routes = [('POST', '/inference', form, {'Content-Type': ctype}), ('GET', '/health', None, {}), ('GET', '/stream/info', None, {}),
                  *(('POST', f'/stream/{r}', b'\0\0', {}) for r in ('begin', 'reset', 'cancel', 'feed')),
                  ('OPTIONS', '/inference', None, {}), ('OPTIONS', '/health', None, {}), ('GET', '/', None, {}),
                  ('POST', '/load', form, {'Content-Type': ctype}), ('GET', '/nothing', None, {}), ('HEAD', '/health', None, {})]
        with self.server('program') as s:
            port = s.port

            def ask(method, path, body, headers):
                """The headers first; the body only when no answer came within a second. A refusal comes before
                the body is read, and a body left unread when the server closes would reset the connection, which
                can lose the answer."""
                conn = s.connect()
                try:
                    conn.putrequest(method, path, skip_host='Host' in headers, skip_accept_encoding=True)
                    for k, v in headers.items():
                        conn.putheader(k, v)
                    if body is not None:
                        conn.putheader('Content-Length', str(len(body)))
                    conn.endheaders()
                    if body and not select.select([conn.sock], [], [], 1.0)[0]:
                        conn.send(body)
                    r = conn.getresponse()
                    return r.status, r.read(), {k.lower(): v for k, v in r.getheaders()}
                finally:
                    conn.close()

            def seen():
                return s.log().count(': processing (')
            for headers, what in [({'Origin': 'http://example.com'}, 'a page of another site'), ({'Origin': 'null'}, 'a page of no site'),
                                  ({'Origin': f'http://127.0.0.1:{port}'}, 'a page of its own'),
                                  ({'Sec-Fetch-Site': 'cross-site'}, 'a browser without Origin'),
                                  *(({'Host': h}, f'Host {h!r}') for h in (
                                      'example.com', f'example.com:{port}', '127.0.0.1', f'127.0.0.1:{port + 1}', f'127.0.0.1.example.com:{port}',
                                      f'localhost.example.com:{port}', ''))]:
                before = seen()
                for method, path, body, own in routes:
                    status, text, got = ask(method, path, body, {**own, **headers})
                    c.same(status, 403, f'{method} {path}: {what}')
                    c(method == 'HEAD' or json.loads(text)['status'] == 'forbidden', f'{method} {path}: {what}: the answer', text)
                    c.same(got.get('connection'), 'close', f'{method} {path}: {what}: the connection ends')
                c.same(seen(), before, f'nothing is decoded: {what}')
            for host in (f'127.0.0.1:{port}', f'localhost:{port}', f'LOCALHOST:{port}', f'[::1]:{port}'):
                before = seen()
                c.same([ask(m, p, b, {**own, 'Host': host})[0] for m, p, b, own in routes[:3]], [200, 200, 503], f'Host {host!r}')
                c.same(seen(), before + 1, f'Host {host!r} is decoded')
            for method, path, body, own in routes:
                status, _, got = ask(method, path, body, own)
                c.same([k for k in got if k.startswith('access-control')], [], f'{method} {path}: no Access-Control header')
                if path in ('/', '/load', '/nothing') or method == 'OPTIONS':
                    c.same(status, 404, f'{method} {path} is not there')
            # what comes after a refused request on its connection is not read as another one
            next_one = f'GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n'
            for line, header, want in [('POST /inference', 'Origin: null', b'403'), ('POST /' + 'x' * 9000, 'Origin: null', b'414'),
                                       ('POST /inference', 'Range: x', b'416')]:
                got = self.raw(s, f'{line} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n{header}\r\nContent-Length: {len(next_one)}\r\n\r\n{next_one}'.encode())
                c(got.count(b'HTTP/1.1 ') <= 1 and b'"ok"' not in got and b'(still open)' not in got, f'one answer: {header}, {len(line)}', got[:200])
                c(got[9:12] in (want, b''), f'the answer: {header}, {len(line)}', got[:60])
            # control: a second request on a kept connection is answered when it comes after the first answer, as the
            # program sends. (Two requests that arrive together get one answer, from 0.4.2 on: httplib reads each request
            # of a connection with a buffer of its own, so the bytes of the second one are not kept.)
            with socket.create_connection(('127.0.0.1', port)) as k:
                k.settimeout(5 * self.a.slow)
                answers = 0
                for _ in range(2):
                    k.sendall(next_one.encode())
                    got = b''
                    while b'"ok"' not in got:
                        part = k.recv(65536)
                        if not part:
                            break
                        got += part
                    answers += b'"ok"' in got
            c.same(answers, 2, 'two requests in turn on one connection (control)')
            # a body has Content-Length and a limit (patch 0037): refused after the headers, the body is never sent
            host = f'Host: 127.0.0.1:{port}\r\n'
            for route in ('/inference', '/stream/feed'):
                for head, want, what in [('Transfer-Encoding: chunked\r\n', b'411', 'chunked'),
                                         ('Transfer-Encoding: chunked\r\nContent-Length: 10\r\n', b'411', 'chunked and a length'),
                                         ('', b'411', 'no length'),
                                         (f'Content-Length: {2**40}\r\n', b'413', 'a body of 1 TiB'),
                                         (f'Content-Length: {24 * 3600 * SAMPLE_RATE * 2 + 1024 * 1024 + 1}\r\n', b'413', 'one byte over the limit')]:
                    before = seen()
                    got = self.raw(s, f'POST {route} HTTP/1.1\r\n{host}{head}\r\n'.encode())
                    c(got[9:12] == want and b'(still open)' not in got, f'{route}: {what}: {want.decode()} at once', got[:80])
                    c.same(seen(), before, f'{route}: {what}: nothing is decoded')
            got = self.raw(s, f'GET /health HTTP/1.1\r\n{host}Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n'.encode())
            c.same(got[9:12], b'411', 'GET with Transfer-Encoding')
        with self.server('program-open', extra=['--host', '0.0.0.0']) as s:
            c.same(s.request('GET', '/health', headers={'Host': 'gateway:80'})[0], 200, 'a server for other computers takes any Host')
            c.same(s.request('GET', '/health', headers={'Host': 'gateway:80', 'Origin': 'null'})[0], 403, 'and no web page')

    def case_files(self):
        """A file is as long as the sound in it, whatever its header says (patch 0034)."""
        c = self.check
        fields = [*NO_VAD, ('duration', '50')]

        def ask(s, sound):
            body, ctype = multipart(fields, sound)
            status, r = s.request('POST', '/inference', body=body, headers={'Content-Type': ctype})
            return (status, round(r['duration'], 2)) if status == 200 else status

        def wav(channels, says):
            """3 s of silence; the header says `says` seconds."""
            data, rate = b'\0\0' * channels * 3 * SAMPLE_RATE, 2 * channels * SAMPLE_RATE
            return b'RIFF' + struct.pack('<I', 36 + says * rate) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, channels, SAMPLE_RATE, rate,
                                                                                         2 * channels, 16) \
                + b'data' + struct.pack('<I', says * rate) + data
        def kind(tag, rate, bits, seconds=1):
            """`seconds` of silence in a WAV of the format tag `tag` (1 PCM, 3 float, 6 A-law, 7 mu-law)."""
            size = bits // 8
            data = (b'\xd5' if tag == 6 else b'\xff' if tag == 7 else b'\0') * size * rate * seconds
            return b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVEfmt ' \
                + struct.pack('<IHHIIHH', 16, tag, 1, rate, rate * size, size, bits) + b'data' + struct.pack('<I', len(data)) + data

        def mp3(seconds):
            """MPEG-1 layer III frames of silence, mono, 44.1 kHz, 128 kbit/s: a header and zeros, 417 bytes each."""
            return (b'\xff\xfb\x90\xc4' + bytes(413)) * int(seconds * 44100 / 1152)

        hours = 3 * 3600
        for name, extra in (('mono', []), ('stereo', ['-di'])):     # -di keeps the two channels
            with self.server('files-' + name, extra=extra) as s:
                for channels in (1, 2):
                    what = f'{name}, WAV with {channels} channels'
                    c.same(ask(s, wav(channels, 3)), (200, 3.0), f'{what} (control)')
                    c.same(ask(s, wav(channels, 2)), (200, 2.0), f'{what}: the header says less')
                    c.same(ask(s, wav(channels, hours)), (200, 3.0), f'{what}: the header says more')
                    # WAV only (patch 0037): the 0.4.2 engine decoded these, and said 3.0 and 2.0
                    what = f'{name}, FLAC with {channels} channels'
                    c.same(ask(s, silent_flac(3, channels)), 400, f'{what}')
                    c.same(ask(s, silent_flac(3, channels, hours)), 400, f'{what}: the header says more')
                c.same(ask(s, wav(1, 3)[:44]), 400, f'{name}: a file without sound')
                c.same(ask(s, mp3(3)), 400, f'{name}: MP3')
                c.same(ask(s, b'OggS\0\2' + bytes(200)), 400, f'{name}: Ogg')
                for tag, what in ((6, 'A-law'), (7, 'mu-law')):
                    c.same(ask(s, kind(tag, 8000, 8)), 400, f'{name}: WAV of {what}')
                for rate in (1, 7999):
                    c.same(ask(s, kind(1, rate, 16)), 400, f'{name}: WAV at {rate} Hz')
                for tag, rate, bits in ((1, 8000, 16), (1, 8000, 8), (1, 48000, 24), (3, 16000, 32), (1, 384000, 16)):
                    c.same(ask(s, kind(tag, rate, bits)), (200, 1.0), f'{name}: WAV, tag {tag}, {rate} Hz, {bits} bit (control)')
            log = s.log()
            c('neither PCM nor float' in log and 'below 8000 Hz' in log and 'WAV only' in log,
              f'{name}: the log says why each kind was refused')

    def case_char_probs(self):
        """The field char_probs (patch 0047, #568): one probability for each character of the text as it is sent. The
        tiny model writes what it writes, cut characters included; tests/test-server-char-probs.cpp of the patched
        tree pins the values for made tokens."""
        c = self.check
        sound = self.clip[:12 * SAMPLE_RATE]
        base = [(k, v) for k, v in NO_VAD if k not in ('response_format', 'vad')]

        def ask(s, response_format, pcm=sound, **more):
            fields = dict([('response_format', response_format), ('vad', 'false'), *base], **more)
            body, ctype = multipart(list(fields.items()), wav_bytes(pcm))
            conn = s.connect()
            try:
                conn.request('POST', '/inference', body=body, headers={'Content-Type': ctype})
                r = conn.getresponse()
                raw = r.read()
                c.same(r.status, 200, f'/inference, {response_format} {more}')
                return raw
            finally:
                conn.close()

        with self.server('char-probs') as s:
            c.same(s.request('GET', '/health')[1].get('features'), ['start_prompt', 'char_probs'], '/health names the field')
            plain = {form: ask(s, form) for form in ('text', 'json', 'verbose_json')}
            for form, before in plain.items():
                c.same(ask(s, form, char_probs='false'), before, f'{form}: char_probs=false is no field')
            c.same(ask(s, 'text', char_probs='true'), plain['text'], 'the text format stays as it is')
            text = plain['text'].decode('utf-8', 'replace')
            c('\n' in text and len(text.strip()) > 0, 'the model wrote something (control)', len(text))
            for form in ('json', 'verbose_json'):
                without, asked = json.loads(plain[form].decode('utf-8')), json.loads(ask(s, form, char_probs='true'))
                probs = asked.pop('char_probs', None)
                c.same(asked, without, f'{form}: all else as without the field')
                if form == 'json':      # verbose_json cuts the segments at 60 characters, as without the field
                    c.same(asked['text'], text, f'{form}: the text of response_format=text')
                written = asked['text']
                c.same(len(probs or []), len(written), f'{form}: one value for each character')
                c(all(p is None or 0 <= p <= 1 for p in probs or []), f'{form}: probabilities or null')
                c(any(p is not None for p in probs or []), f'{form}: some are known (control)')
                c(all(p is None for ch, p in zip(written, probs or []) if ch == '\n'), f'{form}: a line break has none')
            if self.a.vad:
                empty = json.loads(ask(s, 'json', np.zeros(3 * SAMPLE_RATE, dtype=sound.dtype), char_probs='true',
                                       vad='true', vad_threshold='0.5'))
                c.same((empty['text'], empty.get('char_probs')), ('', []), 'no speech: an empty text and an empty list')

    def case_long_log(self):
        """A log line longer than the library's buffer of 1024 bytes (patch 0048): a request's language that no model
        knows is written into the log whole, and the server goes on. Without the patch one such request ended it
        (SIGSEGV). tests/test-whisper-log-long.cpp of the patched tree compares the texts at the border."""
        c = self.check
        sound = self.clip[:3 * SAMPLE_RATE]
        head = "whisper_lang_id: unknown language '"

        def status_of(s, fields):
            try:
                return s.infer(sound, fields, timeout=60 + 60 * self.a.slow)[0]
            except OSError as e:
                return type(e).__name__
        with self.server('long-log') as s:
            for size in (1023, 1024, 70000):        # the whole line, its line break included; 1023 is the last that fits
                language = ('x' * size)[:size - len(head) - 2]
                before = len(s.log())
                status = status_of(s, [*dict(NO_VAD, language=language).items()])
                c(isinstance(status, int), f'a language of {len(language)} bytes: the server answers', status)
                c(f"{head}{language}'\n" in s.log()[before:], f'a line of {size} bytes: the log has it whole')
                c.same(status_of(s, NO_VAD), 200, f'after a line of {size} bytes: the request as the program sends it')

    def case_fields(self):
        """Every number of a request has a range (patches 0035, 0036)."""
        c = self.check
        sound, most = self.clip[:3 * SAMPLE_RATE], str(2**31 - 1)
        finite = (('nan', 'inf', '-inf', '1e50'), ('-3e38', '0', '3e38'))
        times = (('-1', '60001', 'nan', '1e30'), ('0', '60000'))
        ranges = {      # refused, taken
            'offset_t': (('-10', '-5000'), ('0', '1000', most)),
            'offset_n': (('-1', most), ('0', '1000000000')),
            'duration': (('-1', '2147483648'), ('0', '1', most)),
            'max_context': (('-2', '99999999999'), ('-1', '0', '1', '2', '3', '224', most)),
            'max_len': (('-2',), ('-1', '0', '1', most)),
            'best_of': (('-2', '9', most), ('-1', '0', '1', '5', '8')),
            'beam_size': (('-2', '9', most), ('-1', '0', '1', '5', '8')),
            'audio_ctx': (('-1', '9999', 'nan', 'inf', '1e30'), ('0', '1', '500', '1500')),
            'word_thold': finite, 'entropy_thold': finite, 'logprob_thold': finite, 'no_speech_thold': finite,
            'temperature': (('-0.1', '1.1', 'nan', 'inf'), ('-0.00', '0', '1')),
            'temperature_inc': (('-0.1', '1.1', 'nan', '0.009'), ('0', '0.01', '1')),
            'vad_threshold': (('-0.1', '1.1', 'nan'), ('0', '1')),
            'vad_min_speech_duration_ms': times, 'vad_min_silence_duration_ms': times,
            'vad_speech_pad_ms': (('-1', '60001', most), ('0', '60000')),
            'vad_max_speech_duration_s': (('-1', 'nan', 'inf'), ('0', '0.001', '1', '3e38')),
            'vad_samples_overlap': (('-0.1', '1.1', 'nan'), ('0', '1')),
        }

        def one(s, field, value, response_format='verbose_json'):
            fields = FIELDS if field.startswith('vad_') and self.a.vad else NO_VAD
            try:
                return s.infer(sound, [*dict(fields, **{'response_format': response_format, field: value}).items()], timeout=20 + 60 * self.a.slow)[0]
            except OSError as e:
                return type(e).__name__
        with self.server('fields') as s:
            # the first answer of a fresh engine differs from the later ones (from 0.4.2 on, also with temperature_inc 0):
            # the request is asked twice, and the second answer is the one that must come again at the end
            # no_speech_prob of a segment moves in its last digits with the requests before (from 0.4.2 on, e.g.
            # 2.58e-08 -> 2.00e-08): it is left out of the comparison, everything else must be the same
            def steady(answer):
                status, r = answer
                if isinstance(r, dict):
                    r = {**r, 'segments': [{k: v for k, v in g.items() if k != 'no_speech_prob'} for g in r.get('segments', [])]}
                return status, r
            c.same(s.infer(sound, NO_VAD)[0], 200, 'the request as the program sends it, first on this engine')
            want = steady(s.infer(sound, NO_VAD))
            c.same(want[0], 200, 'the request as the program sends it (control)')
            c.same(steady(s.infer(sound, NO_VAD)), want, 'the same request a third time (control)')
            for field, (refused, taken) in ranges.items():
                for value in refused:
                    before = len(s.log())
                    c.same(one(s, field, value), 400, f'{field}={value}')
                    c(f'error: {field} is out of range\n' in s.log()[before:], f'{field}={value}: the log names it')
                for value in taken:
                    c.same(one(s, field, value, 'srt' if field == 'offset_n' else 'verbose_json'), 200, f'{field}={value}')
            for field in ('diarize', 'tinydiarize', 'debug_mode'):
                c.same([one(s, field, v) for v in ('true', '1', 'false')], [400, 400, 200], field)
            c.same(one(s, 'temperature', 'x'), 500, 'no number at all, as before')
            # a prompt above 64 KiB: its last 64 KiB are used, cut at the start of a character (patch 0037)
            words = '、'.join(f'專有名詞{i:05d}號' for i in range(6000))    # a word list of 137,997 bytes, Chinese
            data = words.encode()
            cut = len(data) - 65536
            c((data[cut] & 0xC0) == 0x80, 'the cut falls inside a character (else this part proves nothing)', cut)
            while (data[cut] & 0xC0) == 0x80:
                cut += 1
            last = data[cut:].decode()

            def answer(prompt):
                fields = [*dict(NO_VAD, prompt=prompt, response_format='verbose_json').items()]
                status, r = s.infer(sound, fields, timeout=60 + 60 * self.a.slow)
                if not isinstance(r, dict):
                    return status, r
                return status, r.get('text'), [(g.get('start'), g.get('end'), g.get('text')) for g in r.get('segments', [])]
            before = len(s.log())
            long_answer, last_answer = answer(words), answer(last)
            c.same(long_answer[0], 200, f'a prompt of {len(data)} bytes')
            c.same(long_answer, last_answer, 'a long prompt gives the answer of its last 64 KiB alone')
            # the tiny model answers each length of a prompt with another text; its last 224 tokens have one length
            # whatever the start of the list, so a short prompt is the control that this model reads the prompt
            short = words.split('、')[0]
            c(answer(short) != last_answer, 'control: a short prompt gives another answer (else the prompt changes '
                                            'nothing here, and the check above proves nothing)')
            c.same(s.log()[before:].count('its last 65536 bytes are used'), 1, 'the log says it once')
            c(words[:20] not in s.log() and last[-20:] not in s.log(), 'the log holds none of the prompt')
            c.same(answer(words)[0], 200, 'a long prompt again')
            c.same(s.log()[before:].count('its last 65536 bytes are used'), 1, 'and the log does not say it again')

            # the same for start_prompt (patch 0039); the log names the field
            def start_answer(start):
                fields = [*dict(NO_VAD, start_prompt=start, response_format='verbose_json').items()]
                status, r = s.infer(sound, fields, timeout=60 + 60 * self.a.slow)
                return (status, r.get('text'), [(g.get('start'), g.get('end'), g.get('text')) for g in r.get('segments', [])]) \
                    if isinstance(r, dict) else (status, r)
            before = len(s.log())
            long_start = start_answer(words)
            c.same(long_start[0], 200, f'a start_prompt of {len(data)} bytes')
            c.same(long_start, start_answer(last), 'a long start_prompt gives the answer of its last 64 KiB alone')
            c.same(s.log()[before:].count('a start_prompt is longer than 65536 bytes'), 1, 'start_prompt: the log says it once')
            c.same(start_answer(words)[0], 200, 'a long start_prompt again')
            c.same(s.log()[before:].count('a start_prompt is longer than 65536 bytes'), 1, 'start_prompt: and not again')
            c.same(steady(s.infer(sound, NO_VAD)), want, 'the answer after all that')
        if self.a.vad:
            self.vad_edges()
            with self.server('fields-parallel-silence', extra=['-p', '2']) as s:
                # no speech with two processors: no text, not the text of the request before (patch 0038). The voice
                # detection gives the synthetic clip a low probability: at vad_threshold 0.1 it counts as speech
                speech = s.infer(self.clip[:6 * SAMPLE_RATE], [*dict(FIELDS, response_format='json', vad_threshold='0.1').items()])
                silence = s.infer(np.zeros(6 * SAMPLE_RATE, dtype=np.int16), [*dict(FIELDS, response_format='json').items()])
                c(speech[0] == 200 and speech[1].get('text', '').strip() != '', 'two processors: the speech has a text (control)', speech)
                c.same((silence[0], silence[1].get('text', '').strip()), (200, ''), 'two processors: silence after speech has no text')
        with self.server('fields-parallel', extra=['-p', '2']) as s:
            for value in ('0', '1000', '60000', '135000', most):
                c.same(one(s, 'offset_t', value), 200, f'two processors: offset_t={value}')

    def vad_edges(self):
        """Voice detection rounds a start to 10 ms, so the last segment can start behind the last sample when the last
        window of 512 samples holds only r <= 64 of them (patch 0038). Speech, 0.5 s of silence, silence up to the
        window 512*k with k mod 5 = 3 (its start is rounded up by 64 samples), then r loud samples. The voice detection
        gives synthetic sound a low probability, so the thresholds are low too (0.001: every case of the sweep met it
        with the tiny model's silero). The log shows whether the case was met; a run in which it never was proves
        nothing, and says so."""
        c = self.check
        fields = dict(NO_VAD, vad='true', response_format='json', vad_min_speech_duration_ms='0', vad_speech_pad_ms='0',
                      vad_min_silence_duration_ms='0', vad_samples_overlap='0')
        include = re.compile(r'Including segment (\d+): ([\d.]+) - ([\d.]+)')
        met, answers = 0, []
        with self.server('vad-edges') as s:
            for k in (113, 118, 123):
                for r in (64, 48, 16, 1):
                    pcm = np.zeros(512 * k + r, dtype=np.int16)
                    pcm[:2 * SAMPLE_RATE] = self.clip[:2 * SAMPLE_RATE]
                    pcm[512 * k:] = 30000
                    for threshold in ('0.001', '0.003'):
                        before = len(s.log())
                        status, _ = s.infer(pcm, [*dict(fields, vad_threshold=threshold).items()], timeout=60 + 60 * self.a.slow)
                        answers.append(status)
                        starts = [round(float(a) * 100) * 160 for _, a, _ in include.findall(s.log()[before:])]
                        met += bool(starts) and starts[-1] > len(pcm) - 1
            c(met > 0, 'voice detection: a last segment that starts behind the last sample was met at least once '
                       '(else this part proves nothing)', met)
            c.same(set(answers), {200}, 'voice detection at the edge: every request is answered')
            c.same(s.infer(self.clip[:3 * SAMPLE_RATE], NO_VAD)[0], 200, 'the server answers after that')

    def case_api(self):
        c = self.check
        with self.server('api', self.a.adapter) as s:
            c(s.up, 'the server starts with the adapter')
            c.same(s.stream_lines(), START, 'the start-up lines, in order')
            c('block cache' in s.log(), 'the log names the block cache (control of the check without an adapter)')
            status, info = s.request('GET', '/stream/info')
            c.same(status, 200, 'info')
            c(isinstance(info.pop('ftype', None), int), 'info names the ftype')
            c.same(info, {'status': 'ready', 'api': 3, 'adapter': True, 'language': 'zh', 'sample_rate': 16000,
                          'format': 's16le', 'max_feed_bytes': MAX_FEED}, 'info fields')

            # before the first begin
            status, r = self.feed(s, self.clip[:10])
            c.same((status, r['status']), (409, 'no_take'), 'feed before begin')
            status, r = s.post('/stream/reset')
            c.same((status, r['status']), (409, 'no_take'), 'reset before begin')
            c.same(self.cancel(s), (200, {'status': 'ok', 'cancelled': False}), 'cancel with no take')

            # a take
            status, r = s.post('/stream/begin')
            c.same((status, r), (200, {'status': 'ok', 'take': s.take}), 'begin')
            c.same(self.feed(s, self.clip[:0]), (200, {'status': 'ok', 'take': s.take, 'committed': '', 'provisional': '', 'steps': []}),
                   'an empty feed')
            steps, last = self.play(s, self.clip)
            # step k needs 2k + 2.03 s; none closes the piece before 26 s
            n_want = sum(2*k + 2.03 <= len(self.clip)/SAMPLE_RATE for k in range(1, 12))
            c(len(steps) >= n_want, 'every due step ran', (len(steps), n_want))
            c(all(b[0].startswith(x[0]) for x, b in zip(steps, steps[1:])), 'the committed text only grows')
            c(len(last['committed']) > 5, 'the take has committed text', len(last['committed']))
            self.steps = steps
            self.refused(s, last)
            self.guessed(s, last)

            # reset: a new take, no text; the same sound gives the same text
            before = s.take
            c.same(s.post('/stream/reset')[0], 200, 'reset')
            c(s.take > before, 'reset gives a later number')
            c.same(self.feed(s, self.clip[:0])[1]['committed'], '', 'reset drops the text')
            r = self.feed(s, self.clip)[1]
            c(len(r['steps']) >= n_want and all(x['event'] in ('block', 'cut') and x['block_ms'] > 0 and x['decoder_ms'] > 0
                                                for x in r['steps']), 'one feed runs all its steps, with their times')
            c.same((r['committed'], r['provisional']), steps[-1], 'one feed gives the text of many small ones')

            self.cancelling(s)
            self.leaving(s)
            self.concurrent(s)

            # stop with a feed running
            s.post('/stream/begin')
            t = self.running(s)
            self.cancel(s)
            c.same(s.stop(), 0, 'exit code after SIGTERM with a feed running')
            t.join()
            log = s.log()
            c(not any(x in log for text in self.spoken if text for x in (text, text[:12])), 'the log holds none of the text')

    def refused(self, s, last):
        """Requests that are refused leave the take as it was, also on the same connection."""
        c = self.check
        conn = s.connect()
        form, ctype = multipart([], wav_bytes(self.clip))
        take, mine = s.take, f'?take={s.take}'
        for body, query, headers, want, what in [
                (b'\0', mine, {}, (400, 'bad_request'), 'half a sample'),
                (b'\0' * 32001, mine, {}, (400, 'bad_request'), 'an odd number of bytes'),
                (b'\0' * (MAX_FEED + 2), mine, {}, (413, 'too_large'), 'more than 60 s'),
                (b'\0\0', '?take=x', {}, (400, 'bad_request'), 'take=x'),
                (b'\0\0', '?take=0', {}, (400, 'bad_request'), 'take=0'),
                (b'\0\0', '?take=99', {}, (409, 'stale_take'), 'a take that is not the current one'),
                (b'\0\0', mine, {'Origin': 'http://example.com'}, (403, 'forbidden'), 'a web page'),
                (form, mine, {'Content-Type': ctype}, (400, 'bad_request'), 'a form')]:
            status, r = s.request('POST', '/stream/feed' + query, body=body, headers=headers, conn=conn)
            c.same((status, r['status']), want, f'feed: {what}')
        status, r = self.feed(s, self.clip[:0], conn=conn)
        c.same((status, r.get('committed'), r.get('provisional')), (200, last['committed'], last['provisional']),
               'the refused feeds changed nothing')
        # chunked: refused after the headers (patch 0037), the body is never sent
        got = self.raw(s, f'POST /stream/feed HTTP/1.1\r\nHost: 127.0.0.1:{s.port}\r\nTransfer-Encoding: chunked\r\n\r\n'.encode())
        c.same(got[9:12], b'411', 'feed: chunked')
        for route in ('begin', 'reset', 'cancel'):
            c.same(s.post(f'/stream/{route}', headers={'Origin': 'null'}, conn=conn)[0], 403, f'{route}: a web page')
        c.same(s.request('GET', '/stream/info', headers={'Origin': 'null'}, conn=conn)[0], 403, 'info: a web page')
        c.same(self.feed(s, self.clip[:0], conn=conn)[1].get('take'), take, 'the take is still the first one')
        conn.close()

    def guessed(self, s, last):
        """Another account of the computer reaches the port too, and does not know the number of the take (patch 0046):
        it gets no text, no number, and cannot end the take."""
        c, take = self.check, s.take
        far = 10**18 - 1
        for route, query in [('feed', ''), ('cancel', ''), ('feed', '?take=1'), ('cancel', '?take=1'), ('feed', f'?take={far}'),
                             ('cancel', f'?take={far}'), ('feed', f'?take={take - 1}'), ('cancel', f'?take={take + 1}')]:
            status, r = s.post(f'/stream/{route}{query}')
            c.same(status, 400 if not query else 409 if route == 'feed' else 200, f'{route}{query and " with a wrong number"}')
            c(not {'take', 'committed', 'provisional'} & r.keys(), f'{route}{query and " with a wrong number"}: no text, no number', r)
        status, r = self.feed(s, self.clip[:0])
        c.same((status, r.get('committed')), (200, last['committed']), 'the take goes on, with its text (control)')
        with self.server('api-other', self.a.adapter) as other:
            takes = [other.post('/stream/begin')[1]['take'] for _ in range(8)]
        c(all(a < b for a, b in zip(takes, takes[1:])), 'a later take has a higher number')
        low = [n % 2**40 for n in takes]
        c(len(set(low)) == 8 and max(low) > 2**33 and take not in takes and len({b - a for a, b in zip(low, low[1:])}) == 7,
          'the numbers cannot be told from the ones before, or from another start of the server')

    def cancelling(self, s):
        c = self.check
        take = s.post('/stream/begin')[1]['take']
        t = self.running(s)
        c.same(self.quick(s, 'GET', '/stream/info', 'info')[0], 200, 'info during a feed')
        r = self.quick(s, 'POST', f'/stream/cancel?take={take}', 'cancel')
        done = time.monotonic()
        c.same(r, (200, {'status': 'ok', 'cancelled': True}), 'cancel during a feed')
        t.join()
        c.same((t.box['reply'][0], t.box['reply'][1]['status']), (409, 'cancelled'), 'the running feed says it was cancelled')
        self.cancel_ms = round(1000 * (t.box['end'] - done))
        c.same(self.feed(s, self.clip[:10])[1]['status'], 'cancelled', 'feed after cancel')
        c.same(self.cancel(s), (200, {'status': 'ok', 'cancelled': True}), 'cancel twice')
        c.same(s.post('/stream/begin')[0], 200, 'begin after cancel')
        c.same(self.cancel(s, take)[1]['cancelled'], False, 'a late cancel of the take before')
        c.same(self.play(s, self.clip)[0], self.steps, 'the text after a cancelled take')
        self.cancel(s)
        c.same(s.post('/stream/reset')[0], 200, 'reset after cancel')
        c.same(self.feed(s, self.clip[:10])[0], 200, 'feed after cancel and reset')

        # begin twice, then once more while the second take's feed runs
        a, b = s.post('/stream/begin')[1]['take'], s.post('/stream/begin')[1]['take']
        c(b > a, 'a double begin gives a new take')
        t = self.running(s)
        c.same(s.post('/stream/begin')[0], 200, 'begin during a feed')
        t.join()
        c.same(t.box['reply'][1]['status'], 'cancelled', 'begin ends the feed of the take before')
        c.same(self.feed(s, self.clip[:10], b)[1]['status'], 'stale_take', 'feed for the take before')
        c.same(self.play(s, self.clip)[0], self.steps, 'the text of the take after')

    def leaving(self, s):
        """Clients that go away."""
        c = self.check
        s.post('/stream/begin')
        last = self.play(s, self.clip)[1]
        head = f'POST /stream/feed?take=%d HTTP/1.1\r\nHost: 127.0.0.1:{s.port}\r\nContent-Length: %d\r\n\r\n'
        with socket.create_connection(('127.0.0.1', s.port)) as k:  # half a body
            k.sendall((head % (s.take, 320000)).encode() + b'\1' * 100000)
        time.sleep(0.3)
        r = self.feed(s, self.clip[:0])[1]
        c.same((r.get('committed'), r.get('provisional')), (last['committed'], last['provisional']), 'half a body feeds nothing')

        s.post('/stream/begin')
        body = self.long.tobytes()
        with socket.create_connection(('127.0.0.1', s.port)) as k:  # gone while the steps run
            k.sendall((head % (s.take, len(body))).encode() + body)
            time.sleep(self.a.settle)
        t0 = time.monotonic()
        status, r = self.feed(s, self.clip[:0])
        c.same((status, r['status']), (409, 'cancelled'), 'a client that leaves during its feed ends the take')
        self.leave_ms = round(1000 * (time.monotonic() - t0))
        c.same(s.post('/stream/begin')[0], 200, 'begin after a client left')
        c.same(self.play(s, self.clip)[0], self.steps, 'the text after a client left')

    def concurrent(self, s):
        c = self.check
        s.post('/stream/begin')
        t = self.running(s)
        t0 = time.monotonic()
        status, r = s.infer(self.clip[:8 * SAMPLE_RATE], NO_VAD)
        took = time.monotonic() - t0
        c.same(status, 200, '/inference during a feed')
        c(t.is_alive(), '/inference ended before the feed that ran when it came (they are not serialised)', round(took, 2))
        t.join()
        c.same(t.box['reply'][0], 200, 'the feed that ran beside /inference')
        c.same(tokens_of(r), tokens_of(s.infer(self.clip[:8 * SAMPLE_RATE], NO_VAD)[1]),
               '/inference gives the same tokens beside a feed')
        c.same(tokens_of(s.infer(self.clip, NO_VAD)[1]), self.want, '/inference gives the tokens of a server without a stream')

    def case_bad_adapter(self):
        c = self.check
        for name, path, message in [('wrong', self.a.wrong_adapter, 'made for another base model'),
                                    ('missing', os.path.join(self.tmp, 'no-such.gguf'), None)]:
            with self.server('adapter-' + name, path) as s:
                c(s.up, f'{name} adapter: the server starts')
                lines = s.stream_lines()
                c.same(lines[:-1], START[:5], f'{name} adapter: the start-up lines')
                c(lines[-1].startswith(f'failed {ERR_ADAPTER} adapter: '), f'{name} adapter: the failure line', lines[-1])
                if message:
                    c(message in s.log(), f"{name} adapter: the fork's own message")
                status, r = s.request('GET', '/stream/info')
                c.same((status, r['status'], r['code'], r['step']), (503, 'failed', ERR_ADAPTER, 'adapter'), f'{name} adapter: info')
                for route in ('begin', 'feed', 'cancel', 'reset'):
                    c.same(s.post('/stream/' + route, b'\0\0')[0], 503, f'{name} adapter: {route}')
                c.same(tokens_of(s.infer(self.clip, NO_VAD)[1]), self.want, f'{name} adapter: /inference')
        with self.server('language', self.a.adapter, ['--stream-language', 'xx']) as s:
            c.same(s.stream_lines()[-1:], ['failed -1 stream: invalid argument'], 'an unknown --stream-language')

    def library(self, name, source):
        """The path of the LD_PRELOAD library made from `source`."""
        src, lib = (os.path.join(self.tmp, name + end) for end in ('.c', '.so'))
        if not os.path.exists(lib):
            with open(src, 'w') as f:
                f.write(source)
            subprocess.run(['cc', '-shared', '-fPIC', '-O1', '-o', lib, src, '-ldl'], check=True)
        return lib

    def case_threads(self):
        """#402. Each request on another thread of httplib made one more team of OpenMP threads, until the system gave no
        more (patch 0032; a build without OpenMP has no teams, so this can only fail with a build as the releases are).
        And a std::thread that could not be made ended the server (patch 0031)."""
        c = self.check
        with self.server('threads', self.a.adapter) as s:
            def threads():
                """The fewest in a moment: one that has just ended is still listed."""
                counts = []
                for _ in range(20):
                    counts.append(len(os.listdir(f'/proc/{s.proc.pid}/task')))
                    time.sleep(0.01)
                return min(counts)
            c.same(s.post('/stream/begin')[0], 200, 'a take begins')
            seen = []
            for _ in range(8):
                status, r = self.feed(s, self.clip[:6 * SAMPLE_RATE])       # long enough for a step
                c.same((status, bool(r['steps']), s.infer(self.clip, NO_VAD)[0]), (200, True, 200), 'a feed and /inference')
                seen.append(threads())
            c(max(seen) == seen[0], 'the number of threads does not grow with the requests', seen)
            self.queue(s)
        if not self.a.alloc_failures:
            return
        no_threads = os.path.join(self.tmp, 'no-threads')
        s = self.server('no-threads', env={'LD_PRELOAD': self.library('threads', THREADS_SHIM), 'NO_THREADS': no_threads})
        ask = [NO_VAD, dict(NO_VAD, temperature='0.40', beam_size='1', temperature_inc='0.00').items()]    # beam, best of 5
        want = [tokens_of(s.infer(self.clip, list(fields))[1]) for fields in ask]
        c('whisper_run_parallel' not in s.log(), 'every thread was there (control)')
        open(no_threads, 'w').close()
        for fields, tokens in zip(ask, want):
            before = len(s.log())
            try:
                got = tokens_of(s.infer(self.clip, list(fields))[1])
            except OSError as e:
                got = type(e).__name__
            c.same(got, tokens, 'the text with fewer threads than asked for')
            c(re.search(r'whisper_run_parallel: \d of 4 threads', s.log()[before:]), 'threads were missing (control)')
        os.remove(no_threads)
        c.same(s.stop(), 0, 'exit code after SIGTERM')

    def queue(self, s):
        """Requests are answered in the order they came, and one whose client has left is given up, also when it
        was still waiting."""
        c, gone, answered = self.check, 'client disconnected, aborted processing', []
        body, ctype = multipart(NO_VAD, wav_bytes(np.tile(self.long, 5)))
        before, left = s.log().count(gone), [s.connect(), s.connect()]
        for client in left:                             # one that runs, and one that waits behind it
            client.request('POST', '/inference', body=body, headers={'Content-Type': ctype})
            time.sleep(self.a.settle)

        def ask(name):
            answered.append((name, s.infer(self.clip, NO_VAD)[0]))
        threads = [threading.Thread(target=ask, args=(name,)) for name in 'abc']
        for t in threads:
            t.start()
            time.sleep(self.a.settle)
        c.same(answered, [], 'all of them wait (else the case proves nothing)')
        c.same(s.request('GET', '/health')[0], 200, '/health is answered while they wait')
        for client in left:
            client.close()
        for t in threads:
            t.join()
        c.same(answered, [('a', 200), ('b', 200), ('c', 200)], 'first come, first served')
        c.same(s.log().count(gone) - before, 2, 'the requests of the clients that left are given up')

    def failing(self, name, adapter, at, times=0, at_least=None):
        """A server whose allocations of `at_least` bytes or more fail from number `at` on (`times` of them, 0: all),
        and a function that says how many it has made. `at_least` None: --alloc-min."""
        lib, count = self.library('fail', SHIM), os.path.join(self.tmp, name + '.count')
        open(count, 'w').close()

        def made():
            with open(count) as f:
                return len(f.readlines())
        return self.server(name, adapter, env={'LD_PRELOAD': lib, 'FAIL_AT': str(at), 'FAIL_FOR': str(times),
                                               'FAIL_LOG': count, 'FAIL_MIN': str(at_least or self.a.alloc_min)}), made

    def case_kv_growth(self):
        """Patch 0014: whisper_full cannot enlarge its KV cache for the beam (73 MB); it returns an error, and the state
        it was given stays usable. Stock v1.9.6 frees the state and crashes at the second request. Only allocations of
        --kv-min (50 MB) or more fail here: the patch frees the old cache (10 MB) first and allocates it again after the
        failure, and when even that fails, a request that detects the language still stops the process at an assertion."""
        if not self.a.alloc_failures:
            return
        c = self.check
        s, made = self.failing('kv-count', None, 0, at_least=self.a.kv_min)
        before = made()
        want = tokens_of(s.infer(self.clip, NO_VAD)[1])
        c.same(made() - before, 1, 'the first request with a beam makes one large allocation (control)')
        c(len(want) > 10, 'the clip has speech (control)', len(want))
        s.stop()
        s, made = self.failing('kv-fail', None, before + 1, times=2, at_least=self.a.kv_min)
        auto = [(k, 'auto' if k == 'language' else v) for k, v in NO_VAD]  # language detection uses the cache first
        for fields, what in [(NO_VAD, 'the KV cache cannot grow'), (auto, 'the same again, after language detection')]:
            try:
                got = s.infer(self.clip, fields)[0]
            except OSError as e:
                got = type(e).__name__
            c.same(got, 500, f'/inference: {what}')
        c.same(made() - before, 2, 'both requests tried the allocation')
        try:
            got = tokens_of(s.infer(self.clip, NO_VAD)[1])
        except OSError as e:
            got = type(e).__name__
        c.same(got, want, '/inference when there is memory again')
        c(s.log().count('whisper_kv_cache_init() failed for self-attention cache') == 2, "whisper_full's own message, twice")
        c.same(s.stop(), 0, 'exit code after SIGTERM (the state is freed once)')

    def case_alloc_failures(self):
        if not self.a.alloc_failures:
            return
        c = self.check

        def start(n):
            s, made = self.failing(f'fail-{n}', self.a.adapter, n)
            return s, made()
        s, total = start(0)
        c(s.up and s.stream_lines() == START, 'the counting library changes nothing (control)')
        s.stop()
        c(total > 5, 'the start-up makes large allocations (control)', total)
        seen = {}
        for n in range(1, total + 1):
            s, _ = start(n)
            lines, code = s.stream_lines(), s.proc.poll()
            if lines == START[:1] and code is not None and code < 0:
                # whisper.cpp itself aborts in whisper_model_load when the weights do not fit; the last line says where
                seen['model (aborted)'] = seen.get('model (aborted)', 0) + 1
                s.stop()
                continue
            c(code is None or code >= 0, f'allocation {n} fails: no signal', (code, lines[-1:]))
            m = re.match(r'failed (-?\d+) (\w+): ', lines[-1])
            c(bool(m) and lines[-2] == f'allocating {m.group(2)}', f'allocation {n} fails: the failure line names its step', lines[-2:])
            if not m:
                s.stop()
                continue
            step = m.group(2)
            seen[step] = seen.get(step, 0) + 1
            if step in ('model', 'inference'):
                c.same((s.up, code), (False, 3 if step == 'model' else 4), f'allocation {n} ({step}): exit code')
            else:
                c(s.up, f'allocation {n} ({step}): the server runs')
                c.same(int(m.group(1)), ERR_MEMORY, f'allocation {n} ({step}): code')
                c.same(s.request('GET', '/stream/info')[1]['status'], 'failed', f'allocation {n} ({step}): info')
                c.same(tokens_of(s.infer(self.clip, NO_VAD)[1]), self.want, f'allocation {n} ({step}): /inference')
                c.same(s.stop(), 0, f'allocation {n} ({step}): exit code')
            s.stop()
        self.alloc = {'allocations': total, 'failed_at': seen}
        c({'model (aborted)', 'model', 'inference', 'adapter', 'stream', 'buffers'} <= seen.keys(), 'a failure in every allocating step was seen', seen)

    def case_signals(self):
        """Patch 0045 (#532): systemd ends the server and so does the program, a few ms apart. The second SIGTERM ends it
        at once, wherever the orderly end is; a stock server can stand still there for ever, or crash."""
        c = self.check
        for ms in (0, 5, 15, 20, 25, 30, 60):
            with self.server(f'signals-{ms}', self.a.adapter) as s:
                s.proc.send_signal(signal.SIGTERM)
                time.sleep(ms / 1000)
                if s.proc.poll() is None:
                    s.proc.send_signal(signal.SIGTERM)
                try:
                    code = s.proc.wait(5 * self.a.slow)
                except subprocess.TimeoutExpired:
                    code = 'still there'
                c(code in (0, 1), f'two signals, {ms} ms apart: it ends by itself', code)
        with self.server('signals-busy', self.a.adapter) as s:
            c.same(s.post('/stream/begin')[0], 200, 'a take begins')
            feeding = threading.Thread(target=self.feed_until_it_ends, args=(s,))
            feeding.start()
            time.sleep(self.a.settle)
            s.proc.send_signal(signal.SIGTERM)
            time.sleep(0.02)
            c(s.proc.poll() is None, 'the first signal waits for the request (control)')
            s.proc.send_signal(signal.SIGTERM)
            try:
                code = s.proc.wait(5 * self.a.slow)
            except subprocess.TimeoutExpired:
                code = 'still there'
            c.same(code, 1, 'the second one does not wait for it')
            s.stop()
            feeding.join(10)

    def feed_until_it_ends(self, s):
        try:
            self.feed(s, self.long)
        except OSError:
            pass

    def sanitizers(self):
        reports = 0
        for path in self.logs:
            with open(path, encoding='utf-8', errors='replace') as f:
                reports += len(re.findall(r'==ERROR: |WARNING: ThreadSanitizer|runtime error: ', f.read()))
        self.check.same(reports, 0, 'no sanitizer reports in the logs')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ('--server', '--model', '--adapter', '--wrong-adapter', '--clip'):
        p.add_argument(k, required=True)
    p.add_argument('--vad')
    p.add_argument('--alloc-failures', action='store_true')
    p.add_argument('--only', choices=('off', 'tokens', 'program', 'files', 'fields', 'char_probs', 'long_log', 'start_prompt',
                                     'detection', 'windows', 'threads', 'signals', 'kv_growth'),
                   help='one case that needs no other case before it')
    p.add_argument('--settle', type=float, default=0.3, help='seconds until a feed is surely running (default 0.3)')
    p.add_argument('--slow', type=float, default=1.0, help='factor on the time limits, for a sanitizer build')
    p.add_argument('--kv-min', type=int, default=50000000, metavar='BYTES')
    p.add_argument('--alloc-min', type=int, default=1000000, metavar='BYTES')
    p.add_argument('--logs', help="keep the server's logs in this folder")
    p.add_argument('--extra', nargs=argparse.REMAINDER, default=[])
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if a.logs:
            os.makedirs(a.logs, exist_ok=True)
            tmp = a.logs
        s = Suite(a, tmp)
        for case in ([a.only] if a.only else CASES):
            n, t0 = s.check.n, time.monotonic()
            getattr(s, 'case_' + case)()
            print(f'{case}: {s.check.n - n} checks, {time.monotonic() - t0:.0f} s', flush=True)
        s.sanitizers()
        print(json.dumps({'api_test': 'FAIL' if s.check.failed else 'PASS', 'checks': s.check.n, 'failed': s.check.failed,
                          'skipped': s.check.skipped,
                          'feed_ended_after_cancel_ms': s.cancel_ms, 'feed_ended_after_disconnect_ms': s.leave_ms,
                          **s.alloc}))
        return 1 if s.check.failed else 0


if __name__ == '__main__':
    sys.exit(main())
