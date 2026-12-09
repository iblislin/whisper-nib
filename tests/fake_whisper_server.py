# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A stand-in for whisper.cpp's whisper-server, for tests/test_whispercpp_backend.py.

Accepts the real server's start flags (-m, --host, --port, -t, -ng, -vm, ...) plus
`--fake-control <json>`, which picks the behaviour:

    record        path: append one JSON line per event ({"argv": [...]} at start, then the
                  text fields of every /inference request)
    exit_on_start int: print a load error to stderr and exit with this code
    loading_s     float: answer /health with 503 for this long before 200
    prompt_tokens int: the token count the probe should see; logged the way
                  whisper_full_with_state does when max_context is too small
    die_times     int: the first N non-probe /inference requests (counted across restarts
                  via `state`) kill the process without answering
    state         path: counter file for die_times
    http_500      bool: answer non-probe /inference requests with 500
    reply         str: body for response_format=text (default two segment lines)
    segments      list[[start, end, text]]: the segments of a response_format=verbose_json reply,
                  in the shape of whisper-server v1.9.6 (seconds; no start/end when the request
                  says no_timestamps=true; language probabilities unless the request carries
                  no_language_probabilities=true)
    device_lines  list[str]: start-up lines printed to stderr first, before anything else,
                  as ggml prints its device list (e.g. a real "ggml_vulkan: 0 = ..." line)
    using         str: backend named in "whisper_backend_init_gpu: using <X> backend"
                  (e.g. "Vulkan0") when started without -ng; with -ng the fake always
                  prints "no GPU found", as whisper.cpp does
    ftype         int: printed as "whisper_model_load: ftype = N"
    slow_load_with_fa_s  float: sleep this long "loading the model" unless -nfa was given
    print_segments  bool: echo each reply to stdout in the --print-realtime segment format
    progress      list[int]: percentages printed to stderr, one per decoding window of a non-probe
                  request, in the format of whisper-server -pp (v1.9.6 measured): the app must
                  have started it with -pp for them to appear (the fake checks argv)

The fake always prints "whisper_init_with_params_no_state: use gpu / flash attn" lines
from its argv (-ng, -nfa) in the real v1.9.6 format.

Synthetic only: it never sees or produces real dictation.
"""
import json
import os
import sys
import time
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

    record({'argv': argv})

    def err(line):
        sys.stderr.write(line + '\n')
        sys.stderr.flush()

    use_gpu = '-ng' not in argv
    flash = 0 if '-nfa' in argv else 1
    for line in control.get('device_lines', []):
        err(line)
    err(f'whisper_init_with_params_no_state: use gpu    = {int(use_gpu)}')
    err(f'whisper_init_with_params_no_state: flash attn = {flash}')
    if flash and control.get('slow_load_with_fa_s'):
        time.sleep(control['slow_load_with_fa_s'])
    if 'ftype' in control:
        err(f"whisper_model_load: ftype         = {control['ftype']}")
    if not use_gpu:
        err('whisper_backend_init_gpu: no GPU found')
    elif control.get('using'):
        err(f"whisper_backend_init_gpu: using {control['using']} backend")
    if 'exit_on_start' in control:
        sys.stderr.write('whisper_init_from_file_with_params_no_state: failed to open model\n')
        sys.stderr.flush()
        sys.exit(control['exit_on_start'])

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
                    self._send(200, '{"status":"ok"}', 'application/json')
            else:
                self._send(404, 'not found')

        def do_POST(self):
            length = int(self.headers['Content-Length'])
            body = self.rfile.read(length)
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
            record({'fields': fields, 'wav_bytes': wav_len, 'probe': probe})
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
            if control.get('http_500'):
                self._send(500, '{"error":"failed to process audio"}', 'application/json')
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
            if control.get('print_segments'):
                sys.stdout.write(f'[00:00:00.000 --> 00:00:01.000]  {reply.strip()}\n')
                sys.stdout.flush()
            self._send(200, reply)

    host = arg(argv, '--host', default='127.0.0.1')
    port = int(arg(argv, '--port', default='8080'))
    server = ThreadingHTTPServer((host, port), Handler)
    sys.stderr.write(f'whisper server listening at http://{host}:{port}\n')
    sys.stderr.flush()
    server.serve_forever()


if __name__ == '__main__':
    main()
