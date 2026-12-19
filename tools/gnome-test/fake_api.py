#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An OpenAI-compatible transcription endpoint that answers every request with a fixed text (#49,
tools/gnome-test): the paste is under test, not the recognition.

    fake_api.py PORT TEXT_FILE

TEXT_FILE is read again for every request, so a check can change what the next dictation says;
TEXT_FILE.delay, when present, holds the seconds the answer waits (the time a check has to lock
the screen or end the session between the recording and the paste). Each request is logged to
stdout with its time.

The microphone of the container (ALSA's file plugin over the null device) has no clock, so a
recording ends as soon as its silence is read: the waiting happens here instead.
"""
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def main():
    port, text_file = int(sys.argv[1]), sys.argv[2]

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, code, body):
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._answer(404, {'error': 'not found'})

        def do_POST(self):
            length = int(self.headers.get('Content-Length') or 0)
            self.rfile.read(length)
            if not self.path.endswith('/audio/transcriptions'):
                self._answer(404, {'error': 'not found'})
                return
            with open(text_file, encoding='utf-8') as file:
                text = file.read()
            try:
                with open(text_file + '.delay', encoding='utf-8') as file:
                    delay = float(file.read())
            except (OSError, ValueError):
                delay = 0.0
            print(f'{time.time():.3f} transcription {len(text)} characters, answered after '
                  f'{delay} s', flush=True)
            time.sleep(delay)
            self._answer(200, {'text': text})

        def log_message(self, *args):
            pass

    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()


if __name__ == '__main__':
    main()
