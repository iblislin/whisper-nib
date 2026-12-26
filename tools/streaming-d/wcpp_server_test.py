# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""API test of the /stream routes of the whisper.cpp fork's server (#208, patch 0015), against a real model.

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

from whisperwriter import whispercpp_tokens  # noqa: E402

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

STEPS = ['model', 'inference', 'adapter', 'stream', 'buffers', 'warmup']
START = [f'{what} {step}' for step in STEPS for what in ('allocating', 'allocated')] + ['ready']
ERR_MEMORY, ERR_ADAPTER = -4, -7
MAX_FEED = 60 * SAMPLE_RATE * 2
CASES = ('off', 'tokens', 'start_prompt', 'detection', 'windows', 'threads', 'api', 'bad_adapter', 'kv_growth',
         'alloc_failures')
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
        self.n = self.failed = 0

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

    def feed(self, s, pcm, query='', **kw):
        return s.post('/stream/feed' + query, pcm.tobytes(), **kw)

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

    def running(self, s, query=''):
        """A thread that feeds the long body, once it is surely running a step."""
        box = {}

        def go():
            box['reply'] = self.feed(s, self.long, query)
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
            c.same(s.post('/stream/cancel'), (200, {'status': 'ok', 'take': 0, 'cancelled': False}), 'cancel with no take')

            # a take
            c.same(s.post('/stream/begin'), (200, {'status': 'ok', 'take': 1}), 'begin')
            c.same(self.feed(s, self.clip[:0]), (200, {'status': 'ok', 'take': 1, 'committed': '', 'provisional': '', 'steps': []}),
                   'an empty feed')
            steps, last = self.play(s, self.clip)
            # step k needs 2k + 2.03 s; none closes the piece before 26 s
            n_want = sum(2*k + 2.03 <= len(self.clip)/SAMPLE_RATE for k in range(1, 12))
            c(len(steps) >= n_want, 'every due step ran', (len(steps), n_want))
            c(all(b[0].startswith(x[0]) for x, b in zip(steps, steps[1:])), 'the committed text only grows')
            c(len(last['committed']) > 5, 'the take has committed text', len(last['committed']))
            self.steps = steps
            self.refused(s, last)

            # reset: a new take, no text; the same sound gives the same text
            c.same(s.post('/stream/reset'), (200, {'status': 'ok', 'take': 2}), 'reset')
            c.same(self.feed(s, self.clip[:0])[1]['committed'], '', 'reset drops the text')
            r = self.feed(s, self.clip)[1]
            c(len(r['steps']) >= n_want and all(x['event'] in ('block', 'cut') and x['block_ms'] > 0 and x['decoder_ms'] > 0
                                                for x in r['steps']), 'one feed runs all its steps, with their times')
            c.same((r['committed'], r['provisional']), steps[-1], 'one feed gives the text of many small ones')

            self.cancelling(s)
            self.leaving(s)
            self.concurrent(s)

            # /load frees the context the stream lives on
            body, ctype = multipart([('model', self.a.model)], b'')
            status, _ = s.request('POST', '/load', body=body, headers={'Content-Type': ctype})
            c.same(status, 200, '/load')
            c.same(s.stream_lines(), START + START[2:], 'the stream is made again after /load')
            c.same(self.feed(s, self.clip[:10])[1]['status'], 'no_take', 'no take after /load')
            c.same(s.post('/stream/begin')[0], 200, 'begin after /load')
            c.same(self.play(s, self.clip)[0], steps, 'the same text after /load')
            c.same(tokens_of(s.infer(self.clip, NO_VAD)[1]), self.want, '/inference after /load')

            # stop with a feed running
            s.post('/stream/begin')
            t = self.running(s)
            s.post('/stream/cancel')
            c.same(s.stop(), 0, 'exit code after SIGTERM with a feed running')
            t.join()
            log = s.log()
            c(not any(x in log for text in self.spoken if text for x in (text, text[:12])), 'the log holds none of the text')

    def refused(self, s, last):
        """Requests that are refused leave the take as it was, also on the same connection."""
        c = self.check
        conn = s.connect()
        form, ctype = multipart([], wav_bytes(self.clip))
        for body, query, headers, want, what in [
                (b'\0', '', {}, (400, 'bad_request'), 'half a sample'),
                (b'\0' * 32001, '', {}, (400, 'bad_request'), 'an odd number of bytes'),
                (b'\0' * (MAX_FEED + 2), '', {}, (413, 'too_large'), 'more than 60 s'),
                (b'\0\0', '?take=x', {}, (400, 'bad_request'), 'take=x'),
                (b'\0\0', '?take=0', {}, (400, 'bad_request'), 'take=0'),
                (b'\0\0', '?take=99', {}, (409, 'stale_take'), 'a take that is not the current one'),
                (b'\0\0', '', {'Origin': 'http://example.com'}, (403, 'forbidden'), 'a web page'),
                (form, '', {'Content-Type': ctype}, (400, 'bad_request'), 'a form')]:
            status, r = s.request('POST', '/stream/feed' + query, body=body, headers=headers, conn=conn)
            c.same((status, r['status']), want, f'feed: {what}')
        status, r = self.feed(s, self.clip[:0], '?take=1', conn=conn)
        c.same((status, r.get('committed'), r.get('provisional')), (200, last['committed'], last['provisional']),
               'the refused feeds changed nothing')
        # chunked, and longer than a feed may be: read to its end, not kept
        conn.request('POST', '/stream/feed', body=iter([b'\0' * 1000000] * 3), encode_chunked=True,
                     headers={'Transfer-Encoding': 'chunked'})
        r = conn.getresponse()
        r.read()
        c.same(r.status, 413, 'feed: more than 60 s, chunked')
        for route in ('begin', 'reset', 'cancel'):
            c.same(s.post(f'/stream/{route}', headers={'Origin': 'null'}, conn=conn)[0], 403, f'{route}: a web page')
        c.same(s.request('GET', '/stream/info', headers={'Origin': 'null'}, conn=conn)[0], 403, 'info: a web page')
        c.same(self.feed(s, self.clip[:0], conn=conn)[1].get('take'), 1, 'the take is still the first one')
        conn.close()

    def cancelling(self, s):
        c = self.check
        take = s.post('/stream/begin')[1]['take']
        t = self.running(s)
        c.same(self.quick(s, 'GET', '/stream/info', 'info')[0], 200, 'info during a feed')
        r = self.quick(s, 'POST', '/stream/cancel', 'cancel')
        done = time.monotonic()
        c.same(r, (200, {'status': 'ok', 'take': take, 'cancelled': True}), 'cancel during a feed')
        t.join()
        c.same((t.box['reply'][0], t.box['reply'][1]['status']), (409, 'cancelled'), 'the running feed says it was cancelled')
        self.cancel_ms = round(1000 * (t.box['end'] - done))
        c.same(self.feed(s, self.clip[:10])[1]['status'], 'cancelled', 'feed after cancel')
        c.same(s.post('/stream/cancel')[0], 200, 'cancel twice')
        c.same(s.post('/stream/begin')[1], {'status': 'ok', 'take': take + 1}, 'begin after cancel')
        c.same(s.post(f'/stream/cancel?take={take}')[1]['cancelled'], False, 'a late cancel of the take before')
        c.same(self.play(s, self.clip)[0], self.steps, 'the text after a cancelled take')
        s.post('/stream/cancel')
        c.same(s.post('/stream/reset')[1], {'status': 'ok', 'take': take + 2}, 'reset after cancel')
        c.same(self.feed(s, self.clip[:10])[0], 200, 'feed after cancel and reset')

        # begin twice, then once more while the second take's feed runs
        a, b = s.post('/stream/begin')[1]['take'], s.post('/stream/begin')[1]['take']
        c.same(b, a + 1, 'a double begin gives a new take')
        t = self.running(s, f'?take={b}')
        c.same(s.post('/stream/begin'), (200, {'status': 'ok', 'take': b + 1}), 'begin during a feed')
        t.join()
        c.same(t.box['reply'][1]['status'], 'cancelled', 'begin ends the feed of the take before')
        c.same(self.feed(s, self.clip[:10], f'?take={b}')[1]['status'], 'stale_take', 'feed for the take before')
        c.same(self.play(s, self.clip)[0], self.steps, 'the text of the take after')

    def leaving(self, s):
        """Clients that go away."""
        c = self.check
        s.post('/stream/begin')
        last = self.play(s, self.clip)[1]
        head = 'POST /stream/feed HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n'
        with socket.create_connection(('127.0.0.1', s.port)) as k:  # half a body
            k.sendall((head % 320000).encode() + b'\1' * 100000)
        time.sleep(0.3)
        r = self.feed(s, self.clip[:0])[1]
        c.same((r.get('committed'), r.get('provisional')), (last['committed'], last['provisional']), 'half a body feeds nothing')

        s.post('/stream/begin')
        body = self.long.tobytes()
        with socket.create_connection(('127.0.0.1', s.port)) as k:  # gone while the steps run
            k.sendall((head % len(body)).encode() + body)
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
            c.same(s.request('POST', '/stream/begin')[0], 200, 'a take begins')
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
    p.add_argument('--only', choices=('off', 'tokens', 'start_prompt', 'detection', 'windows', 'threads', 'kv_growth'), help='one case that needs no other case before it')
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
                          'feed_ended_after_cancel_ms': s.cancel_ms, 'feed_ended_after_disconnect_ms': s.leave_ms,
                          **s.alloc}))
        return 1 if s.check.failed else 0


if __name__ == '__main__':
    sys.exit(main())
