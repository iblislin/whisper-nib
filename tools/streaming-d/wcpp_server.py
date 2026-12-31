# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The whisper.cpp fork's server (#208, patches 0014 and 0015): does /inference still give stock v1.9.6's tokens, and
what does HTTP cost the streaming preview? And (#465) do two servers give the same texts and times, byte for byte?

  clips   --jfk jfk.wav --voice V.wav ... --out DIR
          the clips of the sameness run, built the same way every time from whisper.cpp's samples/jfk.wav (public
          domain) and ten Common Voice 17.0 zh-TW clips (CC0; the numbers are in VOICES below): joins with pauses,
          speech of over 30 s, noise, two voices at once, faster speech, tones, long noise, one piece repeated.
          No clip is without speech. 15 clips, 135 items with the preview.
  record  --server BIN --model M --vad V --list clips.tsv --out ref.json [--repeat N]
          the reference of one server: for every clip and every option set of PROFILES the dictation text and the
          transcript segments (start, end, text); with --adapter the preview's committed and provisional text after
          every step. The request fields and the server's command line come from the program's own code. The file
          says what it was made with: tree of the build (fork.txt beside the server, or --tree), sha256 of the
          models and clips, device and processor, options. Nothing is written when an item failed or gave no text.
  compare --ref ref.json (--server BIN ... | --results other.json)     or  --old BIN --server BIN ...
          one line for each item that differs: the first place, both sides as hashes (--show-text: as they are),
          then the counts. Exit 0 only when every item that was expected was compared and is equal. A failed
          request, an ended server or an empty text is never equal. A reference made with another model, clips,
          device or options is refused (exit 2).

  A processor run repeats itself; a graphics card may not. The rule for a card, fixed before it is looked at:
    1. record --repeat 3 with the OLD server: old against old twice, same clips, same card. Write down how many
       items differed (it is in ref.json, meta.repeat).
    2. compare --ref ref.json --server NEW --repeat 1. New against old may not differ in more items than that.
    3. Every text that differs is looked at (--show-text), in step 1 and in step 2.
  CUDA or Vulkan build of the old server, and of the new one, on the card:
    record  --server OLD/whisper-server --model M --vad V --adapter A --list clips.tsv --out ref-card.json --repeat 3
    compare --ref ref-card.json --server NEW/whisper-server --model M --vad V --adapter A --list clips.tsv
  (--use-gpu off makes a processor run of a GPU build; the default is on.)

  infer   --server BIN --model M --vad V --list takes.tsv --out out.jsonl [--adapter A [--feed clip.wav]]
          every take through /inference with the app's request fields (beam 5, best of 5, prompt, Silero VAD),
          its token ids to out.jsonl. With --feed the clip is streamed through /stream/feed over and over at
          the same time; the summary says how much of each request really overlapped a running feed.
  compare a.jsonl b.jsonl
          (two files of `infer`) takes with identical tokens. Exit 1 if any differs or the two files do not hold the same takes.
  stream  --server BIN --model M --adapter A --list takes.tsv --out out.jsonl [--chunk-ms 100]
          every take through /stream/feed, chunk by chunk; per step the server's block and decoder time, and
          what the client waited beyond that (the HTTP overhead). [--ref decode.jsonl] compares the text of
          every step with `whisper-stream-decode -o decode.jsonl` on the same list.

takes.tsv: name<TAB>path, a 16 kHz mono file: .f32 (raw float32) or 16 bit .wav. The outputs hold what was
said: they are written with mode 600, and only counts and times are printed. Everything listens on 127.0.0.1 only.
"""
import argparse
import hashlib
import http.client
import io
import json
import os
import platform
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave

import numpy as np

SAMPLE_RATE = 16000
PROMPT = 'WhisperNib、whisper.cpp、GitHub、Linux。'
# whispercpp_backend.build_request_fields, with a prompt and the VAD on
FIELDS = [
    ('response_format', 'verbose_json'), ('language', 'zh'), ('temperature', '0.00'), ('temperature_inc', '0.20'),
    ('beam_size', '5'), ('best_of', '5'), ('no_timestamps', 'false'), ('suppress_nst', 'true'), ('max_context', '224'),
    ('prompt', PROMPT), ('carry_initial_prompt', 'true'), ('vad', 'true'), ('vad_threshold', '0.5'),
    ('vad_min_speech_duration_ms', '0'), ('vad_min_silence_duration_ms', '2000'), ('vad_speech_pad_ms', '400'),
    ('no_language_probabilities', 'true'),
]
LINE = 'whispernib-stream: '


def read_audio(path):
    """A 16 kHz mono file as int16 samples."""
    if path.endswith('.f32'):
        x = np.fromfile(path, dtype='<f4')
        return np.clip(np.round(x * 32768.0), -32768, 32767).astype('<i2')
    with wave.open(path, 'rb') as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise ValueError(f'{path}: not 16 kHz mono 16 bit')
        return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2')


def read_list(path):
    with open(path, encoding='utf-8') as f:
        return [tuple(line.rstrip('\n').split('\t')[:2]) for line in f if '\t' in line]


def wav_bytes(pcm):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.astype('<i2').tobytes())
    return buf.getvalue()


def multipart(fields, wav):
    b = uuid.uuid4().hex
    head = ''.join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields)
    head += (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
             'Content-Type: audio/wav\r\n\r\n')
    return head.encode() + wav + f'\r\n--{b}--\r\n'.encode(), f'multipart/form-data; boundary={b}'


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class Server:
    """One whisper-server child on 127.0.0.1; its log goes to `log` (a path)."""

    def __init__(self, binary, model, log, adapter=None, vad=None, extra=(), env=None, wait_s=600, command=None):
        """`command`: port -> the whole argv, instead of the one made of the other arguments."""
        self.port = free_port()
        self.take = 1       # the number that the last begin or reset gave; 1 is never one
        cmd = [binary, '-m', model, '--host', '127.0.0.1', '--port', str(self.port), '-t', '4']
        if vad:
            cmd += ['-vm', vad]
        if adapter:
            cmd += ['--stream-adapter', adapter]
        if command:
            cmd = command(self.port)
        self.log_path = log
        self._log = open(log, 'wb')
        self.proc = subprocess.Popen(cmd + list(extra), stdout=self._log, stderr=subprocess.STDOUT,
                                     env={**os.environ, **(env or {})})
        self.up = self._wait(wait_s)

    def _wait(self, wait_s):
        end = time.monotonic() + wait_s
        while time.monotonic() < end and self.proc.poll() is None:
            try:
                if self.request('GET', '/health', timeout=5)[0] == 200:
                    return True
            except OSError:
                time.sleep(0.05)
        return False

    def connect(self, timeout=600):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        c.connect()
        c.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return c

    def request(self, method, path, body=None, headers=None, timeout=600, conn=None):
        """(status, body): the body parsed when it is JSON, else as text."""
        c = conn or self.connect(timeout)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            raw = r.read().decode('utf-8')
            return r.status, json.loads(raw) if r.getheader('Content-Type') == 'application/json' else raw
        finally:
            if not conn:
                c.close()

    def post(self, path, body=b'', **kw):
        status, answer = self.request('POST', path, body=body, **kw)
        if status == 200 and path in ('/stream/begin', '/stream/reset'):
            self.take = answer['take']
        return status, answer

    def infer(self, pcm, fields=FIELDS, **kw):
        body, ctype = multipart(fields, wav_bytes(pcm))
        return self.request('POST', '/inference', body=body, headers={'Content-Type': ctype}, **kw)

    def log(self):
        with open(self.log_path, encoding='utf-8', errors='replace') as f:
            return f.read()

    def stream_lines(self):
        """The machine-readable start-up lines, without their prefix."""
        return [line[len(LINE):] for line in self.log().splitlines() if line.startswith(LINE)]

    def stop(self, wait_s=120):
        """SIGTERM; returns the exit code."""
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(wait_s)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self._log.close()
        return self.proc.returncode

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stop()


def tokens_of(reply):
    return [t for s in reply['segments'] for t in s.get('tokens', [])]


class Feeder(threading.Thread):
    """Streams a clip through the preview over and over until stopped; the times a feed was running."""

    def __init__(self, server, pcm, chunk):
        super().__init__(daemon=True)
        self.server, self.pcm, self.chunk = server, pcm, chunk
        self.halt = threading.Event()
        self.busy, self.steps, self.takes, self.errors = [], 0, 0, []

    def run(self):
        c = self.server.connect()
        while not self.halt.is_set():
            self.server.post('/stream/begin', conn=c)
            self.takes += 1
            for at in range(0, len(self.pcm), self.chunk):
                if self.halt.is_set():
                    break
                t0 = time.monotonic()
                status, reply = self.server.post(f'/stream/feed?take={self.server.take}',self.pcm[at:at + self.chunk].tobytes(), conn=c)
                if status != 200:
                    self.errors.append(reply)
                    return
                if reply['steps']:
                    self.steps += len(reply['steps'])
                    self.busy.append((t0, time.monotonic()))
        c.close()

    def overlap(self, a, b):
        return sum(max(0.0, min(b, y) - max(a, x)) for x, y in list(self.busy))


def open_private(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8')


def cmd_infer(a):
    takes = read_list(a.list)
    if not takes:
        sys.exit('no takes')
    with Server(a.server, a.model, a.out + '.log', a.adapter, a.vad, a.extra) as s, open_private(a.out) as out:
        if not s.up:
            sys.exit(f'the server did not start: {a.out}.log')
        feeder = None
        if a.feed:
            feeder = Feeder(s, read_audio(a.feed), SAMPLE_RATE * 2)
            feeder.start()
        ms, spans = [], []
        for name, path in takes:
            t0 = time.monotonic()
            status, reply = s.infer(read_audio(path))
            t1 = time.monotonic()
            if status != 200:
                sys.exit(f'/inference answered {status}')
            ms.append(1000 * (t1 - t0))
            spans.append((t0, t1))
            json.dump({'take': name, 'tokens': tokens_of(reply), 'text': reply['text']}, out, ensure_ascii=False)
            out.write('\n')
        summary = {'takes': len(takes), 'infer_ms_median': round(statistics.median(ms), 1), 'stream': s.stream_lines()[-1:]}
        if feeder:
            feeder.halt.set()
            feeder.join()
            shares = [feeder.overlap(x, y) / (y - x) for x, y in spans]
            summary.update(feed_takes=feeder.takes, feed_steps=feeder.steps, feed_errors=len(feeder.errors),
                           takes_overlapped=sum(v > 0 for v in shares),
                           overlap_share_median=round(statistics.median(shares), 3))
        print(json.dumps(summary))
        return 1 if feeder and (feeder.errors or not feeder.steps) else 0


def cmd_compare(a):
    if len(a.files) != 2:
        if a.files:
            sys.exit('compare takes two files of `infer`, or --ref / --old and --server / --results')
        return cmd_same(a)

    def load(path):
        with open(path, encoding='utf-8') as f:
            return {r['take']: r for r in map(json.loads, f)}
    x, y = load(a.files[0]), load(a.files[1])
    same = sum(x[k]['tokens'] == y[k]['tokens'] for k in x if k in y)
    text = sum(x[k]['text'] == y[k]['text'] for k in x if k in y)
    ok = bool(x) and x.keys() == y.keys() and same == len(x)
    print(json.dumps({'takes_a': len(x), 'takes_b': len(y), 'same_tokens': same, 'same_text': text,
                      'tokens_a': sum(len(r['tokens']) for r in x.values()),
                      'empty_a': sum(not r['tokens'] for r in x.values()), 'identical': ok}))
    return 0 if ok else 1


# -- sameness (#465): the same texts and times from two servers -------------------------------------------------

# Common Voice 17.0 zh-TW (CC0), common_voice_zh-TW_<number>.wav at 16 kHz mono, in the order `clips` takes them
VOICES = (17377226, 17882537, 17894924, 18500715, 18683906, 19306156, 19738232, 19770896, 19777976, 20099205)
WORDS = ['WhisperNib', 'whisper.cpp', 'GitHub', 'Linux', 'Kennedy']
START_PROMPT = '以下是繁體中文的句子。'
# name: language, word list, start prompt, voice detection, condition on previous text. Beam search is the
# program's (build_request_fields). Each is asked for as dictation (text) and as transcript (segments).
PROFILES = {
    'zh-words': ('zh', True, True, True, True),
    'zh-plain': ('zh', False, False, True, True),
    'auto-words': ('auto', True, False, True, False),
    'en-novad': ('en', False, True, False, True),
}
PREVIEW_MIN_S = 4.5         # the first preview step needs 4.03 s of sound
PREVIEW_CHUNK = SAMPLE_RATE // 10
MUST_MATCH = ('models', 'device', 'processor', 'requests', 'server_flags', 'preview_flags', 'clips', 'chunk_samples')


def noise_at(speech, snr_db, seed):
    """`speech` (float) with white noise at `snr_db` under it; the same noise for the same seed."""
    n = np.random.default_rng(seed).standard_normal(len(speech))
    return speech + n * np.sqrt(np.mean(speech ** 2) / np.mean(n ** 2) / 10 ** (snr_db / 10))


def build_clips(jfk, voices):
    """name -> int16 samples, from jfk and the ten voices (float arrays in int16 units)."""
    def gap(s):
        return np.zeros(int(SAMPLE_RATE * s))

    def join(parts, pause):
        return np.concatenate([x for p in parts for x in (p, gap(pause))][:-1])

    def mix(a, b, gain):
        n = max(len(a), len(b))
        return np.pad(a, (0, n - len(a))) + gain * np.pad(b, (0, n - len(b)))

    def faster(x, rate):
        return np.interp(np.arange(0, len(x) - 1, rate), np.arange(len(x)), x)

    def hiss(seconds, seed):
        return 300 * np.random.default_rng(seed).standard_normal(SAMPLE_RATE * seconds)

    v = voices
    tone = 6000 * np.sin(2 * np.pi * 440 * np.arange(SAMPLE_RATE * 2) / SAMPLE_RATE)
    joined = join(v[:4], 0.3)
    out = {
        'jfk': jfk,
        'short': v[4],
        'joined': joined,
        # several windows, voice detection cuts it, long transcript segments
        'long-pauses': join([jfk, v[5], v[6], jfk, v[7], v[8], v[9], jfk, v[0], v[1]], 2.7),
        # over 30 s without a pause: the preview's cut, windows inside speech
        'long-run': join([jfk, v[2], v[3], jfk, v[4], v[5]], 0.05),
        'noise-0db': noise_at(joined, 0, 1),
        'noise-m6db': noise_at(join(v[4:8], 0.5), -6, 2),
        'two-voices': mix(join(v[:3], 0.1), join(v[5:8], 0.1), 0.8),
        'two-languages': mix(jfk, join(v[8:10], 0.2), 0.6),
        'quiet-noisy': 0.03 * noise_at(jfk, 3, 3),
        'fast': faster(join([jfk, v[9]], 0.2), 1.6),
        'tones': join([tone, v[1], tone, gap(6), v[3], tone], 0.2),
        # the last three were searched for: without them three known-bad builds looked the same as the server
        # they were made from. Long noise after speech: no_speech_thold. One piece over and over (low token
        # entropy, long wrapped segments): entropy_thold and word_thold
        'noise-tail': np.concatenate([v[4], hiss(30, 300), v[5], hiss(20, 301)]),
        'repeat-en': np.concatenate([jfk[int(3.2 * SAMPLE_RATE):int(7.7 * SAMPLE_RATE)]] * 6),
        'repeat-zh': np.concatenate([v[9][SAMPLE_RATE // 2:int(3.7 * SAMPLE_RATE)]] * 6),
    }
    return {name: np.clip(np.round(x), -32768, 32767).astype('<i2') for name, x in out.items()}


def cmd_clips(a):
    if len(a.voice) != len(VOICES):
        sys.exit(f'{len(VOICES)} --voice files are needed, in the order of VOICES')
    clips = build_clips(read_audio(a.jfk).astype(float), [read_audio(p).astype(float) for p in a.voice])
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, 'clips.tsv'), 'w', encoding='utf-8') as f:
        for name, pcm in clips.items():
            with open(os.path.join(a.out, name + '.wav'), 'wb') as w:
                w.write(wav_bytes(pcm))
            f.write(f'{name}\t{name}.wav\n')
            print(f'{name}: {len(pcm) / SAMPLE_RATE:.1f} s')
    return 0


def read_clips(path):
    """[(name, int16 samples)] of a list; a relative path is taken from the list's folder."""
    base = os.path.dirname(os.path.abspath(path))
    clips = [(name, read_audio(os.path.join(base, p))) for name, p in read_list(path)]
    if not clips or len({n for n, _ in clips}) != len(clips):
        sys.exit(f'{path}: no clips, or a name twice')
    return clips


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def program():
    """The program's modules that say what it sends, from this checkout's src/."""
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'src')
    if src not in sys.path:
        sys.path.insert(0, src)
    from whispernib import whispercpp_backend, whispercpp_tokens
    return whispercpp_backend, whispercpp_tokens


def program_options(a, server, model, profile, adapter=None):
    """parse_options() of the program for one option set."""
    backend = program()[0]
    language, words, start, vad, condition = PROFILES[profile]
    opts = backend.parse_options({
        'common': {'language': language, 'temperature': 0.0, 'hotwords': WORDS if words else [],
                   'initial_prompt': START_PROMPT if start else ''},
        'local': {'vad_filter': vad, 'condition_on_previous_text': condition},
        'whispercpp': {'server_path': os.path.abspath(server), 'model_path': os.path.abspath(model),
                       'vad_model_path': os.path.abspath(a.vad), 'threads': a.threads,
                       'device': 'gpu' if a.use_gpu == 'on' else 'cpu', 'flash_attn': a.flash_attn,
                       'extra_args': a.extra_args},
    })
    if adapter:
        opts.update(stream_adapter=os.path.abspath(adapter), stream_language='zh')
    return opts


def flags_of(command, opts):
    """The server's options without the program, the port and the folders of the files: what must match."""
    out = command[1:]
    for key in ('model_path', 'vad_model_path', 'stream_adapter'):
        out = [key if x == opts.get(key) else x for x in out]
    out[out.index('--port') + 1] = 'port'
    return out


def build_of(server, tree=None):
    """The tree hash of the server's build: --tree, or fork.txt beside it."""
    fork = os.path.join(os.path.dirname(os.path.abspath(server)), 'fork.txt')
    if tree:
        return tree
    if os.path.isfile(fork):
        with open(fork, encoding='utf-8') as f:
            for line in f:
                if line.startswith('tree: '):
                    return line.split()[1]
    sys.exit(f'{server}: no fork.txt beside it; give --tree')


def infer_item(server, fields, pcm, kind):
    """One /inference request: ('ok'|'empty'|'failed', the value)."""
    backend = program()[0]
    body, ctype = backend.encode_multipart(fields, backend.wav_bytes(pcm, SAMPLE_RATE))
    try:
        c = server.connect()
        try:
            c.request('POST', '/inference', body=body, headers={'Content-Type': ctype})
            r = c.getresponse()
            status, raw = r.status, r.read().decode('utf-8')
        finally:
            c.close()
        if status != 200:
            return 'failed', f'HTTP {status}'
        if kind == 'text':
            value = backend.text_from_response(raw)
            return ('ok' if value.strip() else 'empty'), value
        value = [list(s) for s in backend.segments_from_verbose_json(raw)]
        return ('ok' if any(s[2].strip() for s in value) else 'empty'), value
    except Exception as e:      # noqa: BLE001 -- whatever it is, this item is not equal to anything
        return 'failed', type(e).__name__


def preview_item(server, pcm):
    """One take through the preview: after every feed that ran a step [samples sent, steps, committed,
    provisional]."""
    seen = []
    try:
        status, answer = server.post('/stream/begin')
        if status != 200:
            return 'failed', f'begin: HTTP {status}'
        for at in range(0, len(pcm), PREVIEW_CHUNK):
            body = pcm[at:at + PREVIEW_CHUNK].tobytes()
            status, r = server.post(f'/stream/feed?take={server.take}', body)
            if status != 200:
                return 'failed', f'feed: HTTP {status}'
            if r['steps']:
                seen.append([min(at + PREVIEW_CHUNK, len(pcm)),
                             [[s['event'], s['piece'], s['step']] for s in r['steps']],
                             r['committed'], r['provisional']])
    except Exception as e:      # noqa: BLE001 -- as above
        return 'failed', type(e).__name__
    return ('ok' if any(x[2] or x[3] for x in seen) else 'empty'), seen


def expected_keys(meta):
    """Every item a run with this meta has to have."""
    keys = [f'{profile}/{kind}/{name}' for name in meta['clips'] for profile in meta['requests'] for kind in
            meta['requests'][profile]]
    if meta['preview_flags'] is not None:
        keys += [f'preview/preview/{name}' for name, c in meta['clips'].items() if c['seconds'] >= PREVIEW_MIN_S]
    return keys


def processor():
    """The processor's name: the build picks its code by it, so another one is another device."""
    try:
        with open('/proc/cpuinfo', encoding='utf-8') as f:
            return next(line.split(':', 1)[1].strip() for line in f if line.startswith('model name'))
    except (OSError, StopIteration):
        return platform.processor()


def device_of(backend, server, opts):
    log = backend.DeviceLog()
    for line in server.log().splitlines():
        log.feed(line)
    return log.resolve(opts['use_gpu'])[0], log.prompt_bpe


def run_server(a, binary, clips):
    """Every item of one server: {'meta': ..., 'results': {key: [status, value]}}."""
    backend, tokens = program()
    preview_model = a.preview_model or a.model
    tree = build_of(binary, a.tree)
    opts = {p: program_options(a, binary, a.model, p) for p in PROFILES}
    first = next(iter(opts.values()))
    vocabulary = tokens.vocabulary_for(first['model_path'])
    models = {'model': sha256_of(a.model), 'vad': sha256_of(a.vad)}
    meta = {'tree': tree, 'processor': processor(), 'models': models,'chunk_samples': PREVIEW_CHUNK, 'preview_flags': None,
            'clips': {n: {'sha256': hashlib.sha256(pcm.tobytes()).hexdigest(),
                          'seconds': round(len(pcm) / SAMPLE_RATE, 2)} for n, pcm in clips}}
    results, requests = {}, {}
    with tempfile.TemporaryDirectory(prefix='wcpp-same-') as tmp:
        def start(model, o):
            return Server(binary, model, os.path.join(tmp, 'server.log'),
                          command=lambda port: backend.build_server_command(o, port))

        with start(a.model, first) as s:
            if not s.up:
                sys.exit(f'the server did not start: {s.log()[-2000:]}')
            meta['server_flags'] = flags_of(s.proc.args, first)
            meta['device'], bpe = device_of(backend, s, first)
            for profile, o in opts.items():
                if o['hotwords'] and vocabulary is None:
                    sys.exit(f'{a.model}: the vocabulary cannot be read')
                n = tokens.count_tokens(vocabulary, o['hotwords'], bpe) if o['hotwords'] else 0
                requests[profile] = {
                    kind: backend.build_request_fields(o, n, fmt) for kind, fmt in
                    (('text', backend.RESPONSE_TEXT), ('segments', backend.RESPONSE_VERBOSE_JSON))}
            for name, pcm in clips:
                for profile, kinds in requests.items():
                    for kind, fields in kinds.items():
                        key = f'{profile}/{kind}/{name}'
                        if s.proc.poll() is None:
                            results[key] = infer_item(s, fields, pcm, kind)
                        else:
                            results[key] = ('failed', f'the server ended ({s.proc.returncode})')
        meta['requests'] = {p: {k: [list(x) for x in f] for k, f in r.items()} for p, r in requests.items()}
        if a.adapter:
            o = program_options(a, binary, preview_model, 'zh-plain', a.adapter)
            models.update(preview_model=sha256_of(preview_model), adapter=sha256_of(a.adapter))
            with start(preview_model, o) as s:
                if not s.up or s.stream_lines()[-1:] != ['ready']:
                    sys.exit(f'no preview: {s.log()[-2000:]}')
                meta['preview_flags'] = flags_of(s.proc.args, o)
                for name, pcm in clips:
                    if meta['clips'][name]['seconds'] >= PREVIEW_MIN_S:
                        results[f'preview/preview/{name}'] = (
                            preview_item(s, pcm) if s.proc.poll() is None
                            else ('failed', f'the server ended ({s.proc.returncode})'))
    return {'meta': meta, 'results': {k: list(v) for k, v in results.items()}}


def refusal(ref, new):
    """The names of what differs in how two runs were made; they may not be compared unless it is empty."""
    return [k for k in MUST_MATCH if ref['meta'].get(k) != new['meta'].get(k)]


def short_hash(part):
    return hashlib.sha256(json.dumps(part, ensure_ascii=False).encode()).hexdigest()[:12]


def first_place(kind, old, new):
    """(where two unequal values differ first, the old part there, the new part there)."""
    if kind == 'text':
        i = next((i for i, (x, y) in enumerate(zip(old, new)) if x != y), min(len(old), len(new)))
        return f'character {i} (of {len(old)} / {len(new)})', old, new
    unit, names = (('segment', ('start', 'end', 'text')) if kind == 'segments'
                   else ('step', ('samples sent', 'events', 'committed', 'provisional')))
    for i, (x, y) in enumerate(zip(old, new)):
        for name, p, q in zip(names, x, y):
            if p != q:
                return f'{unit} {i}, {name}', p, q
    i = min(len(old), len(new))
    return f'{unit} {i}: {len(old)} / {len(new)} {unit}s', old[i:], new[i:]


def differences(ref, new):
    """[(key, where, old part, new part, never comparable)] for every expected item that is not equal. An
    item is equal only when both sides answered, with text, and the values are the same."""
    out = []
    for key in dict.fromkeys(expected_keys(ref['meta']) + list(ref['results']) + list(new['results'])):
        a, b = ref['results'].get(key), new['results'].get(key)
        if a is None or b is None:
            out.append((key, 'missing on ' + ('both sides' if a is b else 'the old side' if a is None else
                        'the new side'), None, None, True))
        elif a[0] != 'ok' or b[0] != 'ok':
            said = ' / '.join(x[0] if x[0] != 'failed' else f'failed ({x[1]})' for x in (a, b))
            out.append((key, said, a[1], b[1], True))
        elif a[1] != b[1]:
            where, p, q = first_place(key.split('/')[1], a[1], b[1])
            out.append((key, where, p, q, False))
    return out


def require_items(data):
    """A run that expected nothing compared nothing; that is never a pass."""
    if not expected_keys(data['meta']):
        sys.exit('nothing to compare: no clip or no option set')


def report(ref, new, show_text=False, out=print):
    """Prints the lines and counts of one comparison; the keys that are not equal."""
    found = differences(ref, new)
    for key, where, p, q, _ in found:
        both = (f'{p!r} | {q!r}' if show_text else f'{short_hash(p)} {short_hash(q)}')
        out(f'DIFF {key}: {where}: {both}')
    n = len(set(expected_keys(ref['meta'])) | set(ref['results']) | set(new['results']))
    out(f'compared {n}, equal {n - len(found)}, different {len(found)}'
        f' (of them no answer or no text: {sum(x[4] for x in found)})')
    return [x[0] for x in found]


def write_private(path, data):
    with open_private(path) as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def read_results(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def cmd_record(a):
    clips = read_clips(a.list)
    ref = run_server(a, a.server, clips)
    bad = [(k, v) for k, v in ref['results'].items() if v[0] != 'ok']
    for key, (status, value) in bad:
        print(f'BAD {key}: {status}' + (f' ({value})' if status == 'failed' else ''))
    missing = set(expected_keys(ref['meta'])) - set(ref['results'])
    if bad or missing or not ref['results']:
        print(f'no reference: {len(bad)} items failed or empty, {len(missing)} missing')
        return 1
    differed = {}
    for i in range(2, a.repeat + 1):
        print(f'pass {i} against pass 1:')
        differed.update(dict.fromkeys(report(ref, run_server(a, a.server, clips), a.show_text)))
    ref['meta']['repeat'] = {'passes': a.repeat, 'differed': list(differed)}
    write_private(a.out, ref)
    print(f"reference of {len(ref['results'])} items, tree {ref['meta']['tree']}, device {ref['meta']['device']}: "
          f'{a.out}; {a.repeat} passes, {len(differed)} items did not repeat')
    return 1 if differed else 0


def cmd_same(a):
    """compare --ref / --old against --server / --results."""
    if (a.ref is None) == (a.old is None) or (a.server is None) == (a.results is None):
        sys.exit('compare needs one of --ref / --old and one of --server / --results')
    clips = None
    if a.server or a.old:
        if not (a.model and a.vad and a.list):
            sys.exit('a server to run needs --model, --vad and --list')
        clips = read_clips(a.list)
    ref = read_results(a.ref) if a.ref else run_server(a, a.old, clips)
    worst = 0
    for i in range(a.repeat):
        new = read_results(a.results) if a.results else run_server(a, a.server, clips)
        wrong = refusal(ref, new)
        if wrong:
            print(f"REFUSED: not made the same way: {', '.join(wrong)}")
            return 2
        require_items(ref)
        print(f"old tree {ref['meta']['tree']}, new tree {new['meta']['tree']}, device {new['meta']['device']}")
        worst = max(worst, 1 if report(ref, new, a.show_text) else 0)
        if a.write:
            write_private(a.write, new)
    return worst


def sameness_options(q, server_required):
    q.add_argument('--server', required=server_required)
    q.add_argument('--model', required=server_required)
    q.add_argument('--vad', required=server_required)
    q.add_argument('--list', required=server_required)
    q.add_argument('--adapter', help='the preview adapter: compare the preview too')
    q.add_argument('--preview-model', help='the model of the adapter, when it is not --model')
    q.add_argument('--tree', help="the build's tree hash, when no fork.txt is beside the server")
    q.add_argument('--threads', type=int, default=8)
    q.add_argument('--use-gpu', choices=('on', 'off'), default='on')
    q.add_argument('--flash-attn', choices=('auto', 'on', 'off'), default='auto')
    q.add_argument('--extra-args', default='', help='model_options.whispercpp.extra_args')
    q.add_argument('--repeat', type=int, default=1)
    q.add_argument('--show-text', action='store_true', help='print what differs, not its hashes')


def pct(v, p):
    return round(float(np.percentile(v, p)), 2)


def cmd_stream(a):
    ref = {}
    if a.ref:
        with open(a.ref, encoding='utf-8') as f:
            for r in map(json.loads, f):
                if r['kind'] != 'finish':
                    ref.setdefault(r['take'], []).append((r['committed'], r['provisional']))
    chunk = SAMPLE_RATE * a.chunk_ms // 1000
    step, block, decoder, over, idle, same, n_ref = [], [], [], [], [], 0, 0
    with Server(a.server, a.model, a.out + '.log', a.adapter, None, a.extra) as s, open_private(a.out) as out:
        if not s.up or s.stream_lines()[-1:] != ['ready']:
            sys.exit(f'no stream: {a.out}.log')
        c = s.connect()
        for name, path in read_list(a.list):
            pcm = read_audio(path)
            s.post('/stream/begin', conn=c)
            seen = []
            for at in range(0, len(pcm), chunk):
                body = pcm[at:at + chunk].tobytes()
                t0 = time.perf_counter()
                status, r = s.post(f'/stream/feed?take={s.take}', body, conn=c)
                wall = 1000 * (time.perf_counter() - t0)
                if status != 200:
                    sys.exit(f'/stream/feed answered {status}')
                if not r['steps']:
                    idle.append(wall)
                    continue
                over.append(wall - sum(x['block_ms'] + x['decoder_ms'] for x in r['steps']))
                for x in r['steps']:
                    if x['event'] == 'block':
                        block.append(x['block_ms'])
                        decoder.append(x['decoder_ms'])
                        step.append(x['block_ms'] + x['decoder_ms'])
                seen.append((r['committed'], r['provisional']))
                json.dump({'take': name, **r}, out, ensure_ascii=False)
                out.write('\n')
            if a.ref:
                want = ref.get(name, [])
                n_ref += len(want)
                same += sum(x == y for x, y in zip(seen, want)) if len(seen) == len(want) else 0
        c.close()
    # count, median, p90, maximum
    q = {k: [len(v), pct(v, 50), pct(v, 90), pct(v, 100)] if v else None for k, v in
         [('step_ms', step), ('block_ms', block), ('decoder_ms', decoder), ('http_over_step_ms', over), ('feed_without_step_ms', idle)]}
    if a.ref:
        q.update(ref_steps=n_ref, same_text_steps=same)
    print(json.dumps(q))
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    for name in ('infer', 'stream'):
        q = sub.add_parser(name)
        for k in ('--server', '--model', '--list', '--out'):
            q.add_argument(k, required=True)
        q.add_argument('--adapter', required=name == 'stream')
        q.add_argument('--extra', nargs=argparse.REMAINDER, default=[], help='more server options (last)')
        if name == 'infer':
            q.add_argument('--vad', required=True)
            q.add_argument('--feed')
        else:
            q.add_argument('--chunk-ms', type=int, default=100)
            q.add_argument('--ref')
    q = sub.add_parser('compare')
    q.add_argument('files', nargs='*', help='two files of `infer`')
    q.add_argument('--ref', help='a file of `record`')
    q.add_argument('--old', help='the old server, run now instead of --ref')
    q.add_argument('--results', help='the other side as a file of `record`')
    q.add_argument('--write', help="the new server's results, as `record` writes them")
    sameness_options(q, False)
    q = sub.add_parser('record')
    sameness_options(q, True)
    q.add_argument('--out', required=True)
    q = sub.add_parser('clips')
    q.add_argument('--jfk', required=True)
    q.add_argument('--voice', nargs='+', required=True)
    q.add_argument('--out', required=True)
    a = p.parse_args()
    return {'infer': cmd_infer, 'compare': cmd_compare, 'stream': cmd_stream, 'record': cmd_record,
            'clips': cmd_clips}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
