# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The whisper.cpp fork's server (#208, patches 0014 and 0015): does /inference still give stock v1.9.6's tokens, and
what does HTTP cost the streaming preview?

  infer   --server BIN --model M --vad V --list takes.tsv --out out.jsonl [--adapter A [--feed clip.wav]]
          every take through /inference with the app's request fields (beam 5, best of 5, prompt, Silero VAD),
          its token ids to out.jsonl. With --feed the clip is streamed through /stream/feed over and over at
          the same time; the summary says how much of each request really overlapped a running feed.
  compare a.jsonl b.jsonl
          takes with identical tokens. Exit 1 if any differs or the two files do not hold the same takes.
  stream  --server BIN --model M --adapter A --list takes.tsv --out out.jsonl [--chunk-ms 100]
          every take through /stream/feed, chunk by chunk; per step the server's block and decoder time, and
          what the client waited beyond that (the HTTP overhead). [--ref decode.jsonl] compares the text of
          every step with `whisper-stream-decode -o decode.jsonl` on the same list.

takes.tsv: name<TAB>path, a 16 kHz mono file: .f32 (raw float32) or 16 bit .wav. The outputs hold what was
said: they are written with mode 600, and only counts and times are printed. Everything listens on 127.0.0.1 only.
"""
import argparse
import http.client
import io
import json
import os
import signal
import socket
import statistics
import subprocess
import sys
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

    def __init__(self, binary, model, log, adapter=None, vad=None, extra=(), env=None, wait_s=600):
        self.port = free_port()
        self.take = 1       # the number that the last begin or reset gave; 1 is never one
        cmd = [binary, '-m', model, '--host', '127.0.0.1', '--port', str(self.port), '-t', '4']
        if vad:
            cmd += ['-vm', vad]
        if adapter:
            cmd += ['--stream-adapter', adapter]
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
    def load(path):
        with open(path, encoding='utf-8') as f:
            return {r['take']: r for r in map(json.loads, f)}
    x, y = load(a.a), load(a.b)
    same = sum(x[k]['tokens'] == y[k]['tokens'] for k in x if k in y)
    text = sum(x[k]['text'] == y[k]['text'] for k in x if k in y)
    ok = bool(x) and x.keys() == y.keys() and same == len(x)
    print(json.dumps({'takes_a': len(x), 'takes_b': len(y), 'same_tokens': same, 'same_text': text,
                      'tokens_a': sum(len(r['tokens']) for r in x.values()),
                      'empty_a': sum(not r['tokens'] for r in x.values()), 'identical': ok}))
    return 0 if ok else 1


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
    q.add_argument('a')
    q.add_argument('b')
    a = p.parse_args()
    return {'infer': cmd_infer, 'compare': cmd_compare, 'stream': cmd_stream}[a.cmd](a)


if __name__ == '__main__':
    sys.exit(main())
