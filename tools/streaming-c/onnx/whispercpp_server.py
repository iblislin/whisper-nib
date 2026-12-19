#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment, r6 control through whisper.cpp's server: the binary the Windows app ships
(whisper.cpp\\whisper-server.exe, Vulkan), so the numbers are those of the app's engine on that
machine. Standard library only.

  whispercpp_server.py --server PATH --model GGML --clips MANIFEST --audio DIR --out OUT.jsonl

Decoding as r6_engines.py: zh, transcribe, no timestamps, greedy, no temperature fallback, no
prompt. Each clip is one POST /inference; the real-time factor is the sum of the request times
over the sum of the clip lengths (HTTP on 127.0.0.1 included, model load excluded). The server
reports no first-token time, so none is given. Memory: the server's peak working set (psutil,
when installed).
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from bench import clips  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def post(url, path):
    boundary = uuid.uuid4().hex
    with open(path, 'rb') as f:
        audio = f.read()
    parts = []
    for k, v in (('temperature', '0.0'), ('temperature_inc', '0.0'), ('response_format', 'json')):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                 f'Content-Type: audio/wav\r\n\r\n'.encode() + audio + b'\r\n')
    body = b''.join(parts) + f'--{boundary}--\r\n'.encode()
    req = urllib.request.Request(url, body, {'Content-Type': f'multipart/form-data; boundary={boundary}'})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--server', required=True)
    ap.add_argument('--model', required=True)
    ap.add_argument('--clips', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--threads', type=int, default=4)
    a = ap.parse_args()
    port = free_port()
    cmd = [a.server, '-m', a.model, '-l', 'zh', '-bs', '1', '-bo', '1', '-nf', '-nt', '-mc', '0', '-t', str(a.threads),
           '--host', '127.0.0.1', '--port', str(port)]
    log = open(a.out + '.server.log', 'w', encoding='utf-8', errors='replace')
    t = time.perf_counter()
    p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
    url = f'http://127.0.0.1:{port}/inference'
    try:
        while True:
            if p.poll() is not None:
                sys.exit(f'whisper-server exited ({p.returncode}); see {a.out}.server.log')
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=1):
                    break
            except OSError:
                time.sleep(0.5)
        rows = list(clips(a.clips, a.audio, a.limit))
        post(url, rows[0][1])                                   # warm-up
        load_s = time.perf_counter() - t
        out = os.fdopen(os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8')
        compute = sound = 0.0
        import wave
        for name, path in rows:
            with wave.open(path, 'rb') as w:
                dur = w.getnframes() / w.getframerate()
            t = time.perf_counter()
            text = post(url, path).get('text', '').strip()
            sec = time.perf_counter() - t
            compute += sec
            sound += dur
            out.write(json.dumps({'clip': name, 'text': text, 'sec': sec, 'dur': dur}, ensure_ascii=False) + '\n')
        out.close()
        peak = None
        try:
            import psutil
            info = psutil.Process(p.pid).memory_info()
            peak = round(getattr(info, 'peak_wset', info.rss) / 2 ** 20)
        except Exception:       # noqa: BLE001 -- memory is optional
            pass
    finally:
        p.terminate()
        p.wait(timeout=30)
        log.close()
    print(json.dumps({'engine': 'whisper.cpp server', 'server': os.path.basename(a.server),
                      'model': os.path.basename(a.model), 'sound_s': round(sound, 1), 'load_and_warmup_s': round(load_s, 1),
                      'rtf': round(compute / sound, 4), 'first_token': 'not reported by whisper-server',
                      'server_peak_mib': peak}))


if __name__ == '__main__':
    main()
