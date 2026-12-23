# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/server_bench.py (#18, server plan Task 8), against an in-process fake server.

No GPU and no network beyond 127.0.0.1. The fake decodes by sleeping `audio_s * 0.1`, so its
real-time factor is known; a 1-slot lock makes it behave like one GPU.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_server_bench -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import server_bench

# The tool can be timing-sensitive on a loaded machine: tools/run_tests_parallel.py runs this
# module alone, after the parallel shards.
PARALLEL_SAFE = False

SENTINEL = 'ZZ-SENTINEL'            # what the fake recognises
REF_SENTINEL = 'ZZ-REF-SENTINEL'    # what the reference file holds
KEY_SENTINEL = 'zz-key-sentinel-0123456789'
ERR_SENTINEL = 'ZZ-ERROR-BODY-SENTINEL'
RATE = 16000


def write_wav(path, seconds):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b'\x00\x00' * int(RATE * seconds))


def wav_seconds(data):
    with wave.open(io.BytesIO(data), 'rb') as w:
        return w.getnframes() / w.getframerate()


class FakeServer:
    """`speed`: sleep per audio second. `serialise`: one decode at a time (one GPU).
    `reject_when_busy`: answer 503 + Retry-After instead of waiting for the slot.
    `replies`: {file name: text}; any other clip gets SENTINEL. `fail_status`: always answer
    this status with an error body that echoes a sentinel."""

    def __init__(self, speed=0.1, serialise=False, reject_when_busy=False, replies=None,
                 fail_status=None):
        self.speed = speed
        self.lock = threading.Lock() if serialise else None
        self.reject_when_busy = reject_when_busy
        self.replies = replies or {}
        self.fail_status = fail_status
        self.auth_headers = []
        self.fields = {}             # the form fields of the last requests
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                fake.auth_headers.append(self.headers.get('Authorization'))
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length)
                if fake.fail_status:
                    return self.reply(fake.fail_status, {'error': {'message': ERR_SENTINEL}})
                msg = BytesParser(policy=HTTP).parsebytes(
                    b'Content-Type: ' + self.headers['Content-Type'].encode() + b'\r\n\r\n' + body)
                audio = name = None
                for part in msg.iter_parts():
                    if part.get_param('name', header='content-disposition') == 'file':
                        audio = part.get_payload(decode=True)
                        name = part.get_filename()
                    else:
                        fake.fields[part.get_param('name', header='content-disposition')] = \
                            part.get_payload(decode=True).decode().strip()
                seconds = wav_seconds(audio)
                if fake.lock is not None:
                    if fake.reject_when_busy:
                        if not fake.lock.acquire(blocking=False):
                            return self.reply(503, {'error': {'message': ERR_SENTINEL}},
                                              {'Retry-After': '1'})
                    else:
                        fake.lock.acquire()
                try:
                    time.sleep(seconds * fake.speed)
                finally:
                    if fake.lock is not None:
                        fake.lock.release()
                self.reply(200, {'text': fake.replies.get(name, SENTINEL)})

            def reply(self, status, obj, headers=()):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                for k, v in dict(headers).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.url = 'http://127.0.0.1:%d/v1/audio/transcriptions' % self.httpd.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class BenchCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clips = os.path.join(self.tmp.name, 'clips')
        os.mkdir(self.clips)
        for name, seconds in (('a.wav', 1.0), ('b.wav', 2.0)):
            write_wav(os.path.join(self.clips, name), seconds)
        self.key_file = os.path.join(self.tmp.name, 'key')
        with open(self.key_file, 'w') as f:
            f.write(KEY_SENTINEL + '\n')
        self.out = os.path.join(self.tmp.name, 'report.json')

    def argv(self, server, *extra, concurrency='1', warmup='1', repeat='2'):
        return ['--url', server.url, '--key-file', self.key_file, '--clips', self.clips,
                '--concurrency', concurrency, '--warmup', warmup, '--repeat', repeat,
                '--out', self.out, *extra]

    def run_main(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = server_bench.main(argv)
        return code, buf.getvalue()

    def report(self):
        with open(self.out, encoding='utf-8') as f:
            return json.load(f)


class MeasureTest(BenchCase):
    def test_rtf_matches_the_fake(self):
        with FakeServer() as srv:
            code, _ = self.run_main(self.argv(srv))
        self.assertEqual(code, 0)
        level = self.report()['levels'][0]
        self.assertAlmostEqual(level['rtf']['mean'], 0.1, delta=0.02)
        self.assertEqual(level['ok'], 4)       # 2 clips x repeat 2; warm-up is not counted
        self.assertEqual(level['http_503'], 0)

    def test_p95_is_at_least_p50(self):
        with FakeServer() as srv:
            self.run_main(self.argv(srv))
        level = self.report()['levels'][0]
        self.assertGreaterEqual(level['latency_s']['p95'], level['latency_s']['p50'])
        for bucket in level['buckets'].values():
            if bucket['count']:
                self.assertGreaterEqual(bucket['p95_s'], bucket['p50_s'])

    def test_serialised_server_gains_no_throughput_from_concurrency(self):
        with FakeServer(serialise=True) as srv:
            self.run_main(self.argv(srv, concurrency='1,4', repeat='3'))
        one, four = self.report()['levels']
        self.assertEqual((one['concurrency'], four['concurrency']), (1, 4))
        self.assertAlmostEqual(four['throughput_audio_s_per_s'] / one['throughput_audio_s_per_s'],
                               1.0, delta=0.2)

    def test_503_is_counted_apart_from_other_errors(self):
        with FakeServer(serialise=True, reject_when_busy=True) as srv:
            self.run_main(self.argv(srv, concurrency='4', repeat='4', warmup='0'))
        level = self.report()['levels'][0]
        self.assertGreater(level['http_503'], 0)
        self.assertEqual(level['errors'], 0)
        self.assertEqual(level['ok'] + level['http_503'], level['requests'])

    def test_bearer_key_is_sent(self):
        with FakeServer() as srv:
            self.run_main(self.argv(srv, warmup='0', repeat='1'))
        self.assertEqual(set(srv.auth_headers), {'Bearer ' + KEY_SENTINEL})

    def test_gpu_mem_cmd_records_the_peak(self):
        cmd = shlex.join([sys.executable, '-c', 'print(1234)'])
        with FakeServer() as srv:
            self.run_main(self.argv(srv, '--gpu-mem-cmd', cmd, warmup='0', repeat='1'))
        self.assertEqual(self.report()['levels'][0]['peak_vram'], 1234)

    def test_gpu_mem_cmd_is_not_run_through_a_shell(self):
        marker = os.path.join(self.tmp.name, 'shell-ran')
        cmd = 'true; touch ' + shlex.quote(marker)
        with FakeServer() as srv:
            self.run_main(self.argv(srv, '--gpu-mem-cmd', cmd, warmup='0', repeat='1'))
        self.assertFalse(os.path.exists(marker))


class UnitTest(unittest.TestCase):
    def test_cer_of_identical_strings_is_zero(self):
        self.assertEqual(server_bench.cer_fraction('今天天氣很好', '今天天氣很好'), 0)

    def test_cer_counts_edits_over_the_reference_length(self):
        # one substitution in four normalised characters
        self.assertAlmostEqual(server_bench.cer_fraction('abcd', 'abxd'), 0.25)

    def test_bucket_edges(self):
        self.assertEqual(server_bench.bucket_of(5.0), '<=5s')
        self.assertEqual(server_bench.bucket_of(5.01), '5-15s')
        self.assertEqual(server_bench.bucket_of(15.0), '5-15s')
        self.assertEqual(server_bench.bucket_of(15.01), '>15s')

    def test_percentile_interpolates(self):
        self.assertEqual(server_bench.percentile([1, 2, 3, 4], 50), 2.5)
        self.assertEqual(server_bench.percentile([7], 95), 7)
        self.assertEqual(server_bench.percentile([1, 2], 100), 2)


class CerTest(BenchCase):
    def refs_file(self, rows):
        path = os.path.join(self.tmp.name, 'refs.tsv')
        with open(path, 'w', encoding='utf-8') as f:
            for name, text in rows:
                f.write('%s\t%s\n' % (name, text))
        return path

    def test_cer_per_clip_and_corpus(self):
        # a.wav is recognised perfectly, b.wav loses one of four characters
        replies = {'a.wav': 'abcd', 'b.wav': 'abc'}
        refs = self.refs_file([('a.wav', 'abcd'), ('b.wav', 'abcd')])
        with FakeServer(replies=replies) as srv:
            self.run_main(self.argv(srv, '--refs', refs, repeat='1'))
        level = self.report()['levels'][0]
        self.assertEqual(level['per_clip']['a.wav']['cer'], 0)
        self.assertAlmostEqual(level['per_clip']['b.wav']['cer'], 0.25)
        self.assertAlmostEqual(level['cer_corpus'], 1 / 8)
        self.assertEqual((level['per_clip']['a.wav']['edits'], level['per_clip']['b.wav']['edits']),
                         ([0], [1]))
        self.assertEqual(level['per_clip']['b.wav']['ref_chars'], 4)

    def test_no_refs_means_no_cer(self):
        with FakeServer() as srv:
            self.run_main(self.argv(srv, repeat='1'))
        level = self.report()['levels'][0]
        self.assertNotIn('cer_corpus', level)
        self.assertNotIn('cer', level['per_clip']['a.wav'])


class FieldTest(BenchCase):
    def test_extra_fields_are_sent_and_the_report_holds_their_names_only(self):
        with FakeServer(speed=0) as srv:
            self.run_main(self.argv(srv, '--field', 'vad_filter=true', '--field',
                                    'hotwords=a=%s' % SENTINEL, repeat='1'))
        self.assertEqual((srv.fields['vad_filter'], srv.fields['hotwords']), ('true', 'a=' + SENTINEL))
        self.assertEqual(self.report()['params']['extra_fields'], ['vad_filter', 'hotwords'])
        self.assertNotIn(SENTINEL, json.dumps(self.report()))

    def test_a_field_without_a_value_sign_is_refused(self):
        with FakeServer(speed=0) as srv:
            code = server_bench.main(self.argv(srv, '--field', 'vad_filter'))
        self.assertEqual((code, srv.auth_headers), (2, []))


class PrivacyTest(BenchCase):
    """The eval clips are private recordings: no recognised or reference text may reach the report,
    stdout or stderr. Run as a real subprocess so the streams are the process's own."""

    def run_tool(self, srv, *extra):
        refs = os.path.join(self.tmp.name, 'refs.tsv')
        with open(refs, 'w', encoding='utf-8') as f:
            f.write('a.wav\t%s\nb.wav\t%s\n' % (REF_SENTINEL, REF_SENTINEL))
        return subprocess.run(
            [sys.executable, os.path.join(REPO, 'tools', 'server_bench.py'),
             *self.argv(srv, '--refs', refs, *extra)],
            capture_output=True, text=True, timeout=120)

    def assert_clean(self, proc, *sentinels):
        with open(self.out, 'rb') as f:
            report_bytes = f.read()
        streams = {'report': report_bytes.decode('utf-8'), 'stdout': proc.stdout,
                   'stderr': proc.stderr}
        for sentinel in sentinels:
            for where, text in streams.items():
                self.assertNotIn(sentinel, text, '%s leaked in %s' % (sentinel, where))

    def test_transcript_and_reference_never_reach_any_output(self):
        with FakeServer() as srv:
            proc = self.run_tool(srv)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('cer_corpus', self.report()['levels'][0])     # the refs were really used
        self.assert_clean(proc, SENTINEL, REF_SENTINEL, KEY_SENTINEL)

    def test_error_body_never_reaches_any_output(self):
        with FakeServer(fail_status=500) as srv:
            proc = self.run_tool(srv)
        self.assertEqual(proc.returncode, 1)       # nothing succeeded
        self.assertGreater(self.report()['levels'][0]['errors'], 0)
        self.assert_clean(proc, ERR_SENTINEL, REF_SENTINEL, KEY_SENTINEL)

    def test_503_body_never_reaches_any_output(self):
        with FakeServer(serialise=True, reject_when_busy=True) as srv:
            proc = self.run_tool(srv, '--concurrency', '4')
        self.assert_clean(proc, ERR_SENTINEL, SENTINEL, KEY_SENTINEL)


class MisconfiguredTest(BenchCase):
    def test_missing_key_file_is_exit_2(self):
        code, out = self.run_main(['--url', 'http://127.0.0.1:9/', '--key-file',
                                   os.path.join(self.tmp.name, 'nope'), '--clips', self.clips,
                                   '--out', self.out])
        self.assertEqual(code, 2)
        self.assertNotIn(KEY_SENTINEL, out)

    def test_empty_clips_dir_is_exit_2(self):
        empty = os.path.join(self.tmp.name, 'empty')
        os.mkdir(empty)
        code, _ = self.run_main(['--url', 'http://127.0.0.1:9/', '--key-file', self.key_file,
                                 '--clips', empty, '--out', self.out])
        self.assertEqual(code, 2)

    def test_bad_concurrency_is_exit_2(self):
        code, _ = self.run_main(['--url', 'http://127.0.0.1:9/', '--key-file', self.key_file,
                                 '--clips', self.clips, '--out', self.out,
                                 '--concurrency', '1,zero'])
        self.assertEqual(code, 2)


if __name__ == '__main__':
    unittest.main()
