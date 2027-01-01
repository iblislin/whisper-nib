# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A stand-in for whisper.cpp's whisper-server, for tests/test_whispercpp_backend.py.

Accepts the real server's start flags (-m, --host, --port, -t, -ng, -vm, ...) plus
`--fake-control <json>`, which picks the behaviour:

    record        path: append one JSON line per event ({"argv": [...], "pid": N, "alive": [...]}
                  at start, `alive` the earlier fakes of this file that still run, then the text
                  fields of every /inference request)
    exit_on_start int: print a load error to stderr and exit with this code
    loading_s     float: answer /health with 503 for this long before 200
    health        str: the body of that 200; without it a stock server's (patch 0030 adds `features`)
    prompt_tokens int: the token count the probe should see; logged the way
                  whisper_full_with_state does when max_context is too small
    die_times     int: the first N non-probe /inference requests (counted across restarts
                  via `state`) kill the process without answering
    state         path: counter file for die_times, still_starts and still_takes
    still_starts  int: the first N servers stand still before the model load, and never answer (#340)
    still_takes   int: the first N non-probe /inference requests never get an answer
    ignore_term   bool: SIGTERM does not end it
    http_500      answer non-probe /inference requests with 500: true for every server, or a list
                  of the servers that do: 'adapter' (on a GPU with --stream-adapter), 'gpu' (on a
                  GPU without it), 'cpu'
    http_500_while path: http_500 only while that file exists
    http_error    [status, body]: what those requests get instead of the 500 of v1.9.6
    reply         str: body for response_format=text (default two segment lines)
    char_probs    the "char_probs" of a response_format=json reply to char_probs=true (patch 0047,
                  whose `text` is `reply`); without it the field is ignored, as by a stock server
    segments      list[[start, end, text]]: the segments of a response_format=verbose_json reply,
                  in the shape of whisper-server v1.9.6 (seconds; no start/end when the request
                  says no_timestamps=true; language probabilities unless the request carries
                  no_language_probabilities=true)
    bad_models    list[str]: file names of models that do not load, with and without the preview
                  (exit status 3, in the words of patch 0015's server)
    device_lines  list[str]: start-up lines printed to stderr first, before anything else,
                  as ggml prints its device list (e.g. a real "ggml_vulkan: 0 = ..." line)
    using         str: backend named in "whisper_backend_init_gpu: using <X> backend"
                  (e.g. "Vulkan0") when started without -ng; with -ng the fake always
                  prints "no GPU found", as whisper.cpp does. Default "GPUOpenCL": whisper.cpp
                  always names one, and this one has no number, so the app does not know it
    silent_device bool: print neither line (a server with another log)
    ftype         int: printed as "whisper_model_load: ftype = N"
    slow_load_with_fa_s  float: sleep this long "loading the model" unless -nfa was given
    print_segments  bool: echo each reply to stdout in the --print-realtime segment format
    no_gpu        bool: print "no GPU found" although -ng was not given
    stream        dict: be our fork's server (#208, patch 0015): it knows --stream-adapter, prints the
                  `whispernib-stream:` start-up lines and answers GET /stream/info. Keyed by the
                  model's file name ('*' for any other): {} for a stream that works, or
                  {"die_at": STEP}, {"fail": [CODE, STEP]}, {"hang_at": STEP}. An adapter whose
                  name before "-blockcausal" is not in the model's name is refused (-7). Without
                  this key the fake is a stock server: --stream-adapter is an unknown argument, a
                  usage error with exit status 0
    stream_run    dict: how the takes of /stream/* go (FakeStream): {"feed_s": N} makes a feed that
                  runs a step take that long (it stops at a cancel), {"step_ms": N} is the time every
                  step claims, {"cut_at": S} where a piece is cut (default 25.0), {"fail_feed": N} /
                  {"die_feed": N} the Nth feed answers 500 / kills the process, {"hang_while": path}
                  holds every /stream request while that file exists, {"garble_feed": N} answers the
                  Nth feed with text that is not JSON, {"cancel_s": N} answers a cancel that late,
                  {"first_step_ms": N} is the time the take's first step claims
    info_while    path: GET /stream/info is not answered while that file exists (a slow computer);
                  every such request is recorded
    info_dies     bool: GET /stream/info kills the process
    infer_while   path: a non-probe /inference runs while that file exists, and its end is recorded
    take_s        dict: how long a non-probe /inference takes: {"gpu": S, "cpu": S} (#307)
    exit_plain_gpu bool: exit with status 6 when started on a GPU without --stream-adapter
    reuse_port    bool: listen beside another program that allows it, as the real server does on Linux
    progress      list[int]: percentages printed to stderr, one per decoding window of a non-probe
                  request, in the format of whisper-server -pp (v1.9.6 measured): the app must
                  have started it with -pp for them to appear (the fake checks argv)

The fake always prints "whisper_init_with_params_no_state: use gpu / flash attn" lines
from its argv (-ng, -nfa) in the real v1.9.6 format.

Synthetic only: it never sees or produces real dictation.
"""
import hashlib
import json
import os
import signal
import socket
import sys
import threading
import time
import urllib.parse
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def arg(argv, *names, default=None):
    for i, a in enumerate(argv):
        if a in names and i + 1 < len(argv):
            return argv[i + 1]
    return default


DEFAULT_SEGMENTS = [[0.0, 1.5, ' 第一段'], [1.5, 3.25, ' 第二段']]


def verbose_json(fields, control):
    """The body whisper-server v1.9.6 writes for response_format=verbose_json (server.cpp
    lines 1074-1110): segment times are centiseconds * 0.01, so they are multiples of 0.01."""
    rows = control.get('segments', DEFAULT_SEGMENTS)
    segments = []
    for i, (start, end, text) in enumerate(rows):
        segment = {'id': i, 'text': text}
        if fields.get('no_timestamps') != 'true':
            segment['start'] = start
            segment['end'] = end
        segment.update({'tokens': [], 'temperature': 0.0, 'avg_logprob': -0.2,
                        'no_speech_prob': 0.01})
        segments.append(segment)
    body = {'task': 'transcribe', 'language': 'chinese',
            'duration': rows[-1][1] if rows else 0.0,
            'text': ''.join(r[2] for r in rows), 'segments': segments}
    if fields.get('no_language_probabilities') != 'true':
        # what the server computes with a full extra language-detection pass
        body['detected_language'] = 'chinese'
        body['detected_language_probability'] = 0.9
        body['language_probabilities'] = {'zh': 0.9}
    return body


STREAM_STEPS = ('model', 'inference', 'adapter', 'stream', 'buffers', 'warmup')


def still_running(path):
    """The pids of the servers recorded in `path` that have not ended."""
    if not path or not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        pids = [e['pid'] for e in map(json.loads, f) if 'pid' in e]
    alive = []
    for pid in pids:
        try:
            os.kill(pid, 0)
        except OSError:
            continue
        alive.append(pid)
    return alive


def start_stream(model, adapter, specs, err):
    """The start-up of patch 0015's server (examples/server/stream-routes.h): its stderr lines, its
    way to end, and the body of GET /stream/info."""
    if not adapter:
        return {'status': 'off', 'api': 3, 'error': 'the server was started without --stream-adapter'}
    name = os.path.basename(model)
    spec = specs.get(name, specs.get('*', {}))
    if '-' + os.path.basename(adapter).split('-blockcausal')[0] + '-' not in name:
        spec = {'fail': [-7, 'adapter']}
    code, failed = spec.get('fail', (0, None))
    for step in STREAM_STEPS:
        err(f'whispernib-stream: allocating {step}')
        if spec.get('die_at') == step:
            os.kill(os.getpid(), signal.SIGKILL)     # not abort(): no core dump per test
        if spec.get('hang_at') == step:
            time.sleep(600)
        if failed == step:
            err(f'whispernib-stream: failed {code} {step}: it failed')
            if step in ('model', 'inference'):
                sys.exit(3 if step == 'model' else 4)
            return {'status': 'failed', 'api': 3, 'code': code, 'step': step, 'error': 'it failed'}
        err(f'whispernib-stream: allocated {step}')
    err('whispernib-stream: ready')
    return {'status': 'ready', 'api': 3, 'adapter': True, 'ftype': 7, 'language': 'zh',
            'sample_rate': 16000, 'format': 's16le', 'max_feed_bytes': 1920000}


def need(k):
    """Seconds of a piece's sound that its step k reads."""
    return (k * 100 + 100) / 50 + 0.03


class FakeStream:
    """POST /stream/* of the server with patches 0015 and 0046: the same routes, status codes and step
    schedule. Its take numbers count from 1, so that a test can name them. The committed text is COMMITTED once for each finished block of the take, the
    provisional one PROVISIONAL. Each request is recorded when it arrives and when it is answered
    ({"stream": route, "take": N, "bytes": N, "at": t, "end": t, "status": S}, on the system's
    monotonic clock)."""
    COMMITTED, PROVISIONAL = '\u5df2', '\u672a'

    def __init__(self, info, run, record):
        self.info, self.run, self.record = info, run, record
        self.lock = threading.Lock()        # the server's stream_mutex
        self.take = self.last_take = self.cancelled = self.feeds = 0

    def post(self, route, query, body):
        at = time.monotonic()
        self.record({'stream': route, 'take': int(query.get('take', ['0'])[0]), 'bytes': len(body),
                     'at': at})
        while self.run.get('hang_while') and os.path.exists(self.run['hang_while']):
            time.sleep(0.01)
        if route == 'cancel':
            time.sleep(self.run.get('cancel_s', 0))
        if self.info['status'] != 'ready':
            status, answer = 503, self.info
        elif route in ('feed', 'cancel') and not query.get('take'):
            status, answer = 400, {'status': 'bad_request', 'error': 'take is not a take number'}
        else:
            status, answer = getattr(self, route)(int(query.get('take', ['0'])[0]), body)
        self.record({'answered': route, 'take': answer.get('take', 0), 'at': at,
                     'end': time.monotonic(), 'status': status})
        return status, answer

    def begin(self, _take, _body):
        self.cancelled = max(self.cancelled, self.take)
        with self.lock:
            self.last_take += 1
            self.take = self.last_take
            self.samples = self.start = self.blocks = 0
            self.piece, self.step = 0, 1
            return 200, {'status': 'ok', 'take': self.take}

    def reset(self, take, body):
        if self.take == 0:
            return 409, {'status': 'no_take', 'error': 'no take was begun'}
        return self.begin(take, body)

    def cancel(self, take, _body):
        if take == self.take:
            self.cancelled = max(self.cancelled, take)
        return 200, {'status': 'ok', 'cancelled': take == self.take}

    def feed(self, take, body):
        if len(body) > 1920000:
            return 413, {'status': 'too_large', 'error': 'too long'}
        with self.lock:
            current = self.take
            if current == 0:
                return 409, {'status': 'no_take', 'error': 'no take was begun'}
            if take != current:
                return 409, {'status': 'stale_take', 'error': 'not the current take'}
            self.feeds += 1
            if self.run.get('die_feed') == self.feeds:
                os._exit(3)
            if self.run.get('fail_feed') == self.feeds:
                self.cancelled = max(self.cancelled, current)
                return 500, {'status': 'failed', 'code': -5, 'error': 'it failed'}
            self.samples += len(body) // 2
            steps = []
            while self.cancelled < current and \
                    self.samples - self.start >= round(need(self.step) * 16000):
                until = time.monotonic() + self.run.get('feed_s', 0)
                while self.cancelled < current and time.monotonic() < until:
                    time.sleep(0.005)
                cut = need(self.step) >= 26.0
                block_ms = self.run.get('step_ms', 1.0)
                if self.blocks == 0:
                    block_ms = self.run.get('first_step_ms', block_ms)
                steps.append({'event': 'cut' if cut else 'block', 'piece': self.piece,
                              'step': self.step, 'block_ms': block_ms, 'decoder_ms': 0.5,
                              'passes': 1})
                self.blocks += 1
                self.step += 1
                if cut:
                    self.start += round(self.run.get('cut_at', 25.0) * 16000)
                    self.piece, self.step = self.piece + 1, 1
            if self.cancelled >= current:
                return 409, {'status': 'cancelled', 'error': 'the take was cancelled'}
            return 200, {'status': 'ok', 'take': current, 'committed': self.COMMITTED * self.blocks,
                         'provisional': self.PROVISIONAL if self.blocks else '', 'steps': steps}


def main():
    argv = sys.argv[1:]
    control = {}
    path = arg(argv, '--fake-control')
    if path:
        with open(path, encoding='utf-8') as f:
            control = json.load(f)

    def record(obj):
        if control.get('record'):
            with open(control['record'], 'a', encoding='utf-8') as f:
                f.write(json.dumps(obj, ensure_ascii=False) + '\n')

    record({'argv': argv, 'pid': os.getpid(), 'alive': still_running(control.get('record'))})

    def err(line):
        sys.stderr.write(line + '\n')
        sys.stderr.flush()

    def one_of_the_first(name):
        """Whether this is still one of the first control[name], counted across the servers."""
        path, before = f"{control.get('state')}.{name}", 0
        if not control.get(name):
            return False
        if os.path.exists(path):
            with open(path) as f:
                before = int(f.read() or 0)
        with open(path, 'w') as f:
            f.write(str(before + 1))
        return before < control[name]

    if control.get('ignore_term'):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    adapter = arg(argv, '--stream-adapter')
    if adapter and 'stream' not in control:
        err('error: unknown argument: --stream-adapter')
        err('usage: whisper-server [options]')
        sys.exit(0)

    use_gpu = '-ng' not in argv
    flash = 0 if '-nfa' in argv else 1
    for line in control.get('device_lines', []):
        err(line)
    if one_of_the_first('still_starts'):
        # the port is held, not opened: a server of another test shard could answer on it
        with socket.socket() as held:
            held.bind((arg(argv, '--host', default='127.0.0.1'), int(arg(argv, '--port', default='8080'))))
            while True:
                time.sleep(60)
    err(f'whisper_init_with_params_no_state: use gpu    = {int(use_gpu)}')
    err(f'whisper_init_with_params_no_state: flash attn = {flash}')
    if flash and control.get('slow_load_with_fa_s'):
        time.sleep(control['slow_load_with_fa_s'])
    if 'ftype' in control:
        err(f"whisper_model_load: ftype         = {control['ftype']}")
    if not use_gpu or control.get('no_gpu'):
        err('whisper_backend_init_gpu: no GPU found')
    elif not control.get('silent_device'):
        err(f"whisper_backend_init_gpu: using {control.get('using', 'GPUOpenCL')} backend")
    if control.get('exit_plain_gpu') and use_gpu and not adapter:
        sys.exit(6)
    if 'exit_on_start' in control:
        sys.stderr.write('whisper_init_from_file_with_params_no_state: failed to open model\n')
        sys.stderr.flush()
        sys.exit(control['exit_on_start'])
    if os.path.basename(arg(argv, '-m')) in control.get('bad_models', []):
        if adapter:
            err('whispernib-stream: allocating model')
            err('whispernib-stream: failed -2 model: the model could not be loaded')
        err('error: failed to initialize whisper context')
        sys.exit(3)
    info = start_stream(arg(argv, '-m'), adapter, control['stream'], err) if 'stream' in control else None

    stream = FakeStream(info, control.get('stream_run', {}), record) if info is not None else None
    started = time.monotonic()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, ctype='text/html; charset=utf-8'):
            data = body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == '/health':
                if time.monotonic() - started < control.get('loading_s', 0):
                    self._send(503, '{"status":"loading model"}', 'application/json')
                else:
                    self._send(200, control.get('health', '{"status":"ok"}'), 'application/json')
            elif self.path == '/stream/info' and info is not None:
                if control.get('info_while'):
                    record({'info_asked': time.monotonic()})
                while control.get('info_while') and os.path.exists(control['info_while']):
                    time.sleep(0.01)
                if control.get('info_dies'):
                    os._exit(3)
                self._send(200 if info['status'] == 'ready' else 503, json.dumps(info),
                           'application/json')
            else:
                self._send(404, 'not found')

        def do_POST(self):
            length = int(self.headers['Content-Length'])
            body = self.rfile.read(length)
            url = urllib.parse.urlsplit(self.path)
            if url.path.startswith('/stream/') and stream is not None:
                status, answer = stream.post(url.path.split('/')[2], urllib.parse.parse_qs(url.query), body)
                garbled = stream.run.get('garble_feed') == stream.feeds
                self._send(status, stream.COMMITTED * 5 if garbled else json.dumps(answer), 'application/json')
                return
            msg = BytesParser(policy=HTTP).parsebytes(
                b'Content-Type: ' + self.headers['Content-Type'].encode() + b'\r\n\r\n' + body)
            fields, wav_len = {}, None
            for part in msg.iter_parts():
                name = part.get_param('name', header='content-disposition')
                payload = part.get_payload(decode=True)
                if name == 'file':
                    wav_len = len(payload)
                else:
                    fields[name] = payload.decode('utf-8')
            # the token-count probe; a real request for a 1-token prompt also has max_context 2
            probe = fields.get('max_context') == '2' and fields.get('beam_size') == '1'
            record({'fields': fields, 'wav_bytes': wav_len, 'probe': probe,
                    'body_sha256': hashlib.sha256(body).hexdigest(), 'at': time.monotonic()})
            if probe:
                n = control.get('prompt_tokens', 1)
                if fields.get('prompt') and fields.get('carry_initial_prompt') == 'true' and n > 1:
                    sys.stderr.write(f'whisper_full_with_state: initial prompt is too long ({n} tokens), '
                                     'will use only the last 1 tokens\n')
                    sys.stderr.flush()
                self._send(200, ' probe\n')
                return
            if control.get('die_times'):
                died = 0
                if os.path.exists(control['state']):
                    with open(control['state']) as f:
                        died = int(f.read() or 0)
                if died < control['die_times']:
                    with open(control['state'], 'w') as f:
                        f.write(str(died + 1))
                    os._exit(3)
            while one_of_the_first('still_takes'):
                time.sleep(3600)
            time.sleep(control.get('take_s', {}).get('gpu' if use_gpu else 'cpu', 0))
            if control.get('infer_while'):
                while os.path.exists(control['infer_while']):
                    time.sleep(0.01)
                record({'inference_done': time.monotonic()})
            failing = control.get('http_500')
            if isinstance(failing, list):
                failing = ('cpu' if not use_gpu else 'adapter' if adapter else 'gpu') in failing
            if failing and os.path.exists(control.get('http_500_while', control['record'])):
                status, words = control.get('http_error', [500, '{"error":"failed to process audio"}'])
                self._send(status, words, 'application/json')
                return
            if '-pp' in argv:
                for percent in control.get('progress', []):
                    sys.stderr.write(f'whisper_print_progress_callback: progress = {percent:3d}%\n')
                    sys.stderr.flush()
                    time.sleep(control.get('progress_gap_s', 0.05))
            if fields.get('response_format') == 'verbose_json':
                self._send(200, json.dumps(verbose_json(fields, control), ensure_ascii=False),
                           'application/json')
                return
            reply = control.get('reply', ' 第一段\n 第二段\n')
            if fields.get('response_format') == 'json':
                body = {'text': reply}
                if fields.get('char_probs') == 'true' and 'char_probs' in control:
                    body['char_probs'] = control['char_probs']
                self._send(200, json.dumps(body, ensure_ascii=False), 'application/json')
                return
            if control.get('print_segments'):
                sys.stdout.write(f'[00:00:00.000 --> 00:00:01.000]  {reply.strip()}\n')
                sys.stdout.flush()
            self._send(200, reply)

    host = arg(argv, '--host', default='127.0.0.1')
    port = int(arg(argv, '--port', default='8080'))
    ThreadingHTTPServer.allow_reuse_port = control.get('reuse_port', False)
    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError:     # another process took the port meanwhile: the words of v1.9.6's server.cpp
        record({'lost_port': port, 'pid': os.getpid()})
        err(f"\ncouldn't bind to server socket: hostname={host} port={port}\n")
        sys.exit(1)
    sys.stderr.write(f'whisper server listening at http://{host}:{port}\n')
    sys.stderr.flush()
    server.serve_forever()


if __name__ == '__main__':
    main()
