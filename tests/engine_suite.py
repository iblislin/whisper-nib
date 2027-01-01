# Copyright 2027 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The test of whispernib-engine (engine/, #465 step 2) against the real program, with a tiny synthetic model.

  engine_suite.py --engine BIN --model model.bin --vad silero.bin --clip clip.wav [--server whisper-server]
                  [--utf8-test BIN] [--char-probs-test BIN] [--only CASE ...] [--logs DIR] [--slow F] [--sanitizer tsan]

--engine      engine/'s build, in a folder with its libraries (ggml loads its CPU code from the program's folder)
--model       tools/streaming-d/tiny_model.py's model.bin; --clip its clip.wav; --vad whisper.cpp's test Silero model
--server      whisper-server of the same tree: the cases that compare the engine with it (char_probs, same_text)
--utf8-test   whispernib-engine-utf8-test of the same build (case utf8)
--char-probs-test  whispernib-engine-char-probs-test of the same build (case char_probs_rule)
--slow        factor on the waits, for a sanitizer build
--sanitizer   tsan: leave out what only compares texts (TSAN_SKIP) and run a sample of the refused headers; the
              thread sanitizer finds races, not wrong texts, and the ASan job runs all of it (#465 step 3:
              the thread job took 52 of its 60 minutes on GitHub)

Exit 0 only if every check passed. tools/native-sanitizers.sh runs it on builds with -fsanitize=address,undefined and
thread; their reports go to the engine's log, which the last check reads. The client below is the tests' own; the
program's is step 4 of #465. The protocol is engine/README.md.
"""
import argparse
import json
import os
import random
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'streaming-d'))
sys.path.insert(0, os.path.join(REPO, 'src'))
import tiny_model  # noqa: E402
from wcpp_server import SAMPLE_RATE, Server, multipart, read_audio, wav_bytes  # noqa: E402
from wcpp_server_test import SHIM, TOKENIZER, model_with_the_vocabulary  # noqa: E402

from whispernib import whispercpp_tokens  # noqa: E402

TOKEN_TABLE = os.path.join(REPO, 'tests', 'fixtures', 'whispercpp_token_ids.json')
MAX_HEADER = 1 << 20
MAX_SAMPLES = 24 * 3600 * SAMPLE_RATE
K = 8                                                   # engine.h CONNECTIONS
EXIT = {'ok': 0, 'second': 1, 'usage': 2, 'model': 3, 'inference': 4, 'folder': 5, 'path': 6, 'taken': 7, 'lifeline': 8}
# the request as the program sends a dictation (whispercpp_backend.build_request_fields), without the sound's length
PROGRAM = {'op': 'transcribe', 'format': 'text', 'language': 'zh', 'temperature': 0.0, 'temperature_inc': 0.2,
           'beam_size': 5, 'best_of': 5, 'suppress_nst': True, 'max_context': 224,
           'prompt': 'WhisperNib、whisper.cpp、GitHub、Linux。', 'vad': False}
VAD = {'vad': True, 'vad_threshold': 0.5, 'vad_min_speech_duration_ms': 0, 'vad_min_silence_duration_ms': 2000,
       'vad_speech_pad_ms': 400}
_TOO_LONG = re.compile(r'initial prompt is too long \((\d+) tokens\)')
CASES = ('start', 'info', 'broken', 'fuzz', 'cut', 'rights', 'rules_of_test_builds', 'memory', 'ending', 'params', 'connections', 'lifeline', 'signals', 'two', 'queue', 'threads',
         'fields', 'tokens', 'start_prompt', 'detection', 'windows', 'char_probs', 'char_probs_rule', 'utf8',
         'same_text', 'api', 'bad_adapter', 'kv_growth', 'alloc_failures')
# the preview's start-up lines, whisper-server's (wcpp_server_test.START), and its codes
STEPS = ['model', 'inference', 'adapter', 'stream', 'buffers', 'warmup']
START = [f'{what} {step}' for step in STEPS for what in ('allocating', 'allocated')] + ['ready']
ERR_MEMORY, ERR_ADAPTER = -4, -7
MAX_FEED = 60 * SAMPLE_RATE                             # engine.h MAX_FEED_SAMPLES
# Left out under ThreadSanitizer: they compare texts and token counts on the decode path that queue, threads and two
# already run on several threads; the ASan job runs them (the second reader's proposal, #465 step 2)
TSAN_SKIP = ('same_text', 'tokens', 'start_prompt', 'fields')


def frame(header, pcm=None):
    body = json.dumps(header, ensure_ascii=False).encode() if isinstance(header, dict) else header
    return struct.pack('<I', len(body)) + body + (b'' if pcm is None else np.asarray(pcm, dtype='<i2').tobytes())


def read_answer(k):
    """One answer of the socket `k`: the parsed JSON, or what came instead (bytes, 'closed')."""
    data = b''
    while len(data) < 4 or len(data) < 4 + struct.unpack('<I', data[:4])[0]:
        part = k.recv(1 << 20)
        if not part:
            return data or 'closed'
        data += part
    return json.loads(data[4:4 + struct.unpack('<I', data[:4])[0]])


class Engine:
    """One engine: its own 0700 folder, standard input a pipe, the log in a file."""

    def __init__(self, suite, name, model=None, vad='default', extra=(), env=None, folder=None, path=None,
                 wait=True, engine=None, preexec=None, adapter=None):
        self.suite = suite
        self.take = 1           # the number that the last begin or reset gave; 1 is never one
        self.folder = folder or tempfile.mkdtemp(prefix='eng-', dir=suite.sockets)
        if folder is None:
            os.chmod(self.folder, 0o700)
        self.path = path or os.path.join(self.folder, 'e.sock')
        self.log_path = os.path.join(suite.tmp, name + '.log')
        suite.logs.append(self.log_path)
        self._log = open(self.log_path, 'wb')
        cmd = [engine or suite.a.engine, '--socket', self.path, '-m', model or suite.a.model, '-t', '2', '-ng']
        vad = suite.a.vad if vad == 'default' else vad
        if vad:
            cmd += ['-vm', vad]
        if adapter:
            cmd += ['--stream-adapter', adapter]
        self.proc = subprocess.Popen(cmd + list(extra), stdin=subprocess.PIPE, stdout=self._log,
                                     stderr=subprocess.STDOUT, env={**os.environ, **(env or {})}, preexec_fn=preexec)
        self.up = self.wait_ready() if wait else None

    def wait_ready(self, limit=120):
        end = time.monotonic() + limit * self.suite.a.slow
        while time.monotonic() < end and self.proc.poll() is None:
            if 'whispernib-engine: ready' in self.log():
                return True
            time.sleep(0.02)
        return False

    def log(self):
        with open(self.log_path, encoding='utf-8', errors='replace') as f:
            return f.read()

    def connect(self, timeout=60):
        k = socket.socket(socket.AF_UNIX)
        k.settimeout(timeout * self.suite.a.slow)
        k.connect(self.path)
        return k

    def ask(self, header, pcm=None, timeout=120):
        with self.connect(timeout) as k:
            k.sendall(frame(header, pcm))
            return read_answer(k)

    def transcribe(self, pcm, **fields):
        return self.ask({**PROGRAM, **fields, 'samples': len(pcm)}, pcm)

    # the preview (#465 step 3)
    def op(self, name, **fields):
        r = self.ask({'op': name, **fields})
        if name in ('begin', 'reset') and isinstance(r, dict) and r.get('status') == 'ok':
            self.take = r['take']
        return r

    def feed(self, pcm, take=None, timeout=600):
        return self.ask({'op': 'feed', 'take': take or self.take, 'samples': len(pcm)}, pcm, timeout=timeout)

    def cancel(self, take=None):
        return self.op('cancel', take=take or self.take)

    def stream_lines(self):
        """whispernib-stream's start-up lines (whisper-server's words), without their prefix."""
        head = 'whispernib-stream: '
        return [line[len(head):] for line in self.log().splitlines() if line.startswith(head)]

    def raw(self, data, wait=2):
        """What comes back for the bytes `data`, until the engine closes or `wait` s are over."""
        out = b''
        with self.connect() as k:
            k.settimeout(wait * self.suite.a.slow)
            try:
                k.sendall(data)
                while part := k.recv(1 << 16):
                    out += part
            except (ConnectionResetError, BrokenPipeError):
                pass
            except TimeoutError:
                out += b'(still open)'
        return out

    def stop(self, wait=60):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(wait * self.suite.a.slow)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self.proc.stdin:
            self.proc.stdin.close()
        self._log.close()
        return self.proc.returncode

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stop()


def answer_of(data):
    """The JSON of one answer in `data` (bytes from raw()), else None."""
    if not isinstance(data, bytes) or len(data) < 4:
        return None
    n = struct.unpack('<I', data[:4])[0]
    if len(data) < 4 + n:
        return None
    try:
        return json.loads(data[4:4 + n])
    except ValueError:
        return None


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

    def skip(self, what, why):
        """A part that does not run, with the reason: printed, never counted as passed."""
        print(f'SKIP {what}: {why}', flush=True)


class Suite:
    def __init__(self, a, tmp):
        self.a, self.tmp, self.check, self.logs = a, tmp, Checks(), []
        # a short folder for the sockets: a path has at most 107 bytes
        self.sockets = tempfile.mkdtemp(prefix='wne-')
        self.clip = read_audio(a.clip)
        self.short = self.clip[:3 * SAMPLE_RATE]
        self.tsan = getattr(a, 'sanitizer', None) == 'tsan'
        self.cancel_ms = self.leave_ms = self.threads = None       # the preview's figures, in the last line
        self.alloc = {}

    def sample(self, items, keep, what):
        """Under ThreadSanitizer only the items at the places `keep` of the list `items`, and a line that says how
        many were left out; else all of them."""
        items = list(items)
        if not self.tsan:
            return items
        kept = [items[i] for i in keep if -len(items) <= i < len(items)]
        self.check.skip(f'{what}: {len(items) - len(kept)} of {len(items)}', 'under tsan a sample is enough: they never '
                        'reach the computation, and asan runs all of them')
        return kept

    def engine(self, name, **kw):
        return Engine(self, name, **kw)

    def refused(self, e, data, field, what, **kw):
        """The bytes `data` get a bad_request naming `field`, the connection ends, and the engine goes on."""
        c = self.check
        got = e.raw(data, **kw)
        r = answer_of(got)
        c(isinstance(r, dict) and r.get('status') == 'error' and r.get('code') == 'bad_request'
          and r.get('field', '') == field and not got.endswith(b'(still open)'), what, got[:300])
        return r

    def alive(self, e, what):
        r = e.ask({'op': 'info'})
        self.check(isinstance(r, dict) and r.get('status') == 'ok', f'{what}: the engine answers afterwards', r)

    # -- cases -----------------------------------------------------------------------------------

    def case_start(self):
        """The socket's folder and path, the exit codes, `ready`."""
        c, slow = self.check, self.a.slow

        def start(name, **kw):
            e = self.engine(name, wait=False, **kw)
            try:
                code = e.proc.wait(120 * slow)
            except subprocess.TimeoutExpired:
                code = 'still running'
            e.stop()
            return code, e.log()

        base = tempfile.mkdtemp(prefix='wnf-')
        os.chmod(base, 0o700)
        missing = os.path.join(base, 'missing')
        plain = os.path.join(base, 'file')
        open(plain, 'w').close()
        link = os.path.join(base, 'link')
        real = os.path.join(base, 'real')
        os.mkdir(real, 0o700)
        os.symlink(real, link)
        cases = [('missing folder', missing, EXIT['folder'], 'No such file'), ('not a folder', plain, EXIT['folder'], None),
                 ('a link to a folder', link, EXIT['folder'], None)]
        for mode in (0o755, 0o750, 0o711, 0o1700, 0o600):
            d = os.path.join(base, f'mode-{mode:o}')
            os.mkdir(d)
            os.chmod(d, mode)
            cases.append((f'a folder of mode {mode:04o}', d, EXIT['folder'], f'{mode:04o}'))
        for what, folder, want, says in cases:
            code, log = start('start-' + what.replace(' ', '-'), folder=folder, path=os.path.join(folder, 'x.sock'))
            c.same(code, want, f'{what}: exit code')
            c(says is None or says in log, f'{what}: the log says why', log[-300:])
            c('ready' not in log and 'whisper_init' not in log, f'{what}: refused before the model is loaded', log[-300:])
        for mode in (0o755, 0o750, 0o711, 0o1700, 0o600):
            os.chmod(os.path.join(base, f'mode-{mode:o}'), 0o700)
        ok = os.path.join(base, 'real')
        long_path = ok + '/' + 'x' * (108 - len(ok) - 1)
        c.same(len(long_path.encode()), 108, 'a path of 108 bytes (control of the case)')
        c.same(start('start-long', folder=ok, path=long_path)[0], EXIT['path'], 'a path of 108 bytes')
        c.same(start('start-relative', folder=ok, path='x.sock')[0], EXIT['path'], 'a relative path')
        taken = os.path.join(ok, 'taken')
        open(taken, 'w').close()
        c.same(start('start-taken', folder=ok, path=taken)[0], EXIT['taken'], 'something at the path')
        os.remove(taken)
        c.same(start('start-usage', extra=['--nothing'])[0], EXIT['usage'], 'an unknown option')
        # a model path that the library would log in a line of 1,024 bytes or more: refused, the engine does not die
        deep = base
        while len(deep) < 950:
            deep = os.path.join(deep, 'd' * 200)
            os.makedirs(deep, exist_ok=True)
        long_model = os.path.join(deep, 'model.bin')
        os.symlink(self.a.model, long_model)
        code, log = start('start-long-model', model=long_model)
        c.same(code, EXIT['usage'], f'a model path of {len(long_model)} bytes')
        c('more than 900 bytes' in log, 'the log says why', log[-200:])
        bad_model = os.path.join(base, 'bad.bin')
        with open(bad_model, 'wb') as f:
            f.write(b'not a model' * 100)
        c.same(start('start-model', model=bad_model)[0], EXIT['model'], 'a file that is no model')
        # 107 bytes is allowed
        path107 = ok + '/' + 'y' * (107 - len(ok) - 1)
        with self.engine('start-107', folder=ok, path=path107) as e:
            c(e.up, 'a path of 107 bytes')
            st = os.lstat(path107)
            c.same((stat.S_ISSOCK(st.st_mode), st.st_mode & 0o777), (True, 0o600), 'the socket, mode 0600')
            m = re.search(r'whispernib-engine: ready pid=(\d+) protocol=(\d+)', e.log())
            c(m and int(m[1]) == e.proc.pid and m[2] == '1', '`ready` names the pid and the protocol', e.log()[-200:])
            c(e.log().index('whisper_init') < e.log().index('ready'), '`ready` comes after the model')
            c.same(e.stop(), EXIT['ok'], 'exit code after SIGTERM')
            c(not os.path.exists(path107), 'the socket is removed at the end')

    def case_info(self):
        c = self.check
        with self.engine('info') as e:
            r = e.ask({'op': 'info'})
            c.same((r.get('status'), r.get('protocol'), r.get('engine')), ('ok', 1, 'whispernib-engine'), 'info')
            c.same(r.get('features'), ['start_prompt', 'char_probs'], 'info names the fields that whisper.cpp has not')
            c.same((r['model']['multilingual'], r['device']['use_gpu'], r['vad_model'], r['parallel']), (True, False, True, 1),
                   'info: model, device, voice detection, parallel')
            self.refused(e, frame({'op': 'info', 'samples': 0}), 'samples', 'info takes no other field')

    def case_broken(self):
        """Every length, type and range; the engine answers each with bad_request and goes on (patch 0036's rule)."""
        c, e = self.check, self.engine('broken', extra=['--io-limit-ms', str(int(1000 * self.a.slow))])
        with e:
            for n, what in ((0, 0), (1, 1), (MAX_HEADER + 1, 'MAX + 1'), (0xFFFFFFFF, '2^32 - 1')):
                got = e.raw(struct.pack('<I', n) + b'{}')
                r = answer_of(got)
                c(r and r.get('code') == 'bad_request' and 'length' in r.get('error', ''), f'a header of length {what}', got[:200])
            c('whisper_full' not in e.log(), 'nothing was computed (control: the log is read)', e.log()[-200:])
            for data, what in ((b'{', 'no JSON'), (b'[1, 2]', 'an array'), (b'"info"', 'a string'), (b'{"op": "info"} x', 'JSON and more'),
                               (b'{"op": "in\xff"}', 'not UTF-8'), (b'{"op": NaN}', 'NaN'), (b'\0' * 16, 'zeros'),
                               (b'{"op": "transcribe", "samples": 10, "temperature": Infinity}', 'Infinity')):
                self.refused(e, frame(data), '', f'header: {what}')
            self.refused(e, frame(b'{"op": "info", "op": "info"}'), 'op', 'a key twice')
            self.refused(e, frame({'op': 'load'}), 'op', 'an unknown operation')
            self.refused(e, frame({}), 'op', 'no operation')
            self.refused(e, frame({'op': 1}), 'op', 'an operation that is no string')
            self.refused(e, frame({**PROGRAM, 'samples': 10, 'response_format': 'text'}), 'response_format', 'an unknown field')
            for field in ('no_timestamps', 'carry_initial_prompt', 'translate', 'diarize', 'offset_t', 'max_len'):
                self.refused(e, frame({**PROGRAM, 'samples': 10, field: False}), field, f'{field}: not a field of the engine')
            for value, what in ((0, '0'), (-1, '-1'), (MAX_SAMPLES + 1, '24 h + 1'), (2**64, '2^64'), (1.5, '1.5'),
                                ('10', 'a string'), (None, 'null'), (True, 'true')):
                self.refused(e, frame({**PROGRAM, 'samples': value}), 'samples', f'samples {what}')
            self.refused(e, frame({k: v for k, v in PROGRAM.items()}), 'samples', 'no samples')
            # one wrong type and the ranges of every field
            types = {'format': 1, 'language': 1, 'temperature': 'x', 'temperature_inc': True, 'beam_size': 1.5,
                     'best_of': '5', 'suppress_nst': 'true', 'max_context': 2.0, 'prompt': 5, 'start_prompt': None,
                     'vad': 1, 'vad_threshold': [], 'vad_min_speech_duration_ms': 1.5, 'vad_min_silence_duration_ms': {},
                     'vad_speech_pad_ms': False, 'char_probs': 0}
            for field, value in self.sample(types.items(), (0, 3, 8, -1), 'wrong types'):
                self.refused(e, frame({**PROGRAM, 'samples': 10, field: value}), field, f'{field} of a wrong type')
            ranges = {
                'format': ('json', 'verbose_json', ''), 'language': ('xx', '', 'AUTO'),
                'temperature': (-0.1, 1.1, 1e300), 'temperature_inc': (-0.1, 1.1, 0.009),
                'beam_size': (-2, 9, 2**31), 'best_of': (-2, 9, 2**63), 'max_context': (-2, 2**31),
                'vad_threshold': (-0.1, 1.1, -1e300), 'vad_min_speech_duration_ms': (-1, 60001),
                'vad_min_silence_duration_ms': (-1, 60001), 'vad_speech_pad_ms': (-1, 60001, 2**31 - 1),
            }
            fields_kept = ('format', 'temperature', 'beam_size', 'max_context', 'vad_speech_pad_ms')
            for field, values in ranges.items():
                if self.tsan and field not in fields_kept:
                    continue
                for value in (values if not self.tsan else (values[0], values[-1])):
                    before = len(e.log())
                    self.refused(e, frame({**PROGRAM, 'samples': 10, field: value}), field, f'{field}={value!r}')
                    c(f'refused: {field} ' in e.log()[before:], f'{field}={value!r}: the log names it')
            self.refused(e, frame({**PROGRAM, 'samples': 10, 'prompt': 'a\0b'}), 'prompt', 'a zero character in a prompt')
            # a caller's text that would make a log line of 1,024 bytes or more (the library's whisper_log_internal of
            # v1.9.6 uses its arguments twice then, and the engine died: the second reader's finding on b51dc0db)
            if self.tsan:
                left_out = sum(len(v) - (2 if k in fields_kept else 0) for k, v in ranges.items())
                self.check.skip(f'ranges: {left_out} values', f'under tsan both ends of {len(fields_kept)} fields only; '
                                'asan runs all of them')
            for n in self.sample((1000, 1023, 1024, 1100, 5000, 100000), (2, -1), 'long languages'):
                self.refused(e, frame({**PROGRAM, 'samples': 10, 'language': 'x' * n}), 'language', f'a language of {n} bytes')
                self.refused(e, frame({**PROGRAM, 'samples': 10, 'language': '語' * n}), 'language', f'a language of {n} characters')
            r = self.refused(e, frame({**PROGRAM, 'samples': 10, 'y' * 5000: 1}), 'y' * 64, 'a field name of 5000 bytes')
            c(r is not None and len(r.get('error', '')) < 200, 'its answer holds only the name\'s start', len((r or {}).get('error', '')))
            for name in ('chinese', 'Chinese', 'zh', 'zh ', 'english'):
                got = answer_of(e.raw(frame({**PROGRAM, 'samples': 10, 'language': name}, np.zeros(10))))
                c.same((got or {}).get('status'), 'ok' if name in ('chinese', 'zh', 'english') else 'error',
                       f'language {name!r}: as the library names it')
            taken = {'temperature': (0, 1, 0.5), 'temperature_inc': (0, 0.01, 1), 'beam_size': (-1, 0, 1, 8),
                     'best_of': (-1, 0, 8), 'max_context': (-1, 0, 1, 2, 224, 2**31 - 1), 'vad_threshold': (0, 1),
                     'vad_min_speech_duration_ms': (0, 60000), 'vad_speech_pad_ms': (0, 60000), 'language': ('auto', 'en', 'zh')}
            for field, values in self.sample(taken.items(), (0, -1), 'fields that are taken'):
                for value in values:
                    r = e.transcribe(self.short[:SAMPLE_RATE // 2], **{field: value})
                    c.same(r.get('status') if isinstance(r, dict) else r, 'ok', f'{field}={value!r} is taken')
            # less sound than said: the pause limit ends it, with a word
            t0 = time.monotonic()
            got = e.raw(frame({**PROGRAM, 'samples': 100}, np.zeros(50)), wait=10)
            took = time.monotonic() - t0
            r = answer_of(got)
            c(r and r.get('code') == 'timeout', 'less sound than said: timeout', got[:200])
            c(0.9 * self.a.slow <= took < 5 * self.a.slow, 'less sound than said: after the pause limit', round(took, 2))
            # more than said: refused before anything is computed
            before = e.log().count('transcribe:')
            self.refused(e, frame({**PROGRAM, 'samples': 100}, np.zeros(150)), '', 'more sound than said')
            c.same(e.log().count('transcribe:'), before, 'more sound than said: nothing was computed')
            # garbage: whatever it is, an answer or a closed connection, and the engine goes on
            rnd = random.Random(465)
            garbage = [bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 200))) for _ in range(30)]
            for i, data in enumerate(self.sample(garbage, range(5), 'garbage')):
                got = e.raw(data, wait=3)
                c(not got.endswith(b'(still open)'), f'garbage {i}: the connection ends', got[:100])
            self.alive(e, 'garbage')
            r = e.transcribe(self.short)
            c.same(r.get('status'), 'ok', 'the request as the program sends it, after all that')

    def case_cut(self):
        """A request cut at every boundary, and silence after each part: the connection ends after the pause limit,
        the engine goes on. The time of a recognition does not count."""
        c, limit = self.check, 1.0 * self.a.slow
        with self.engine('cut', extra=['--io-limit-ms', str(int(1000 * limit))]) as e:
            pcm = self.short[:SAMPLE_RATE]
            whole = frame({**PROGRAM, 'samples': len(pcm)}, pcm)
            n = struct.unpack('<I', whole[:4])[0]
            places = {'in the length': 2, 'after the length': 4, 'in the header': 4 + n // 2, 'after the header': 4 + n,
                      'in the sound': 4 + n + 1000, 'before the last byte': len(whole) - 1}
            for where, at in places.items():
                # closed there
                with e.connect() as k:
                    k.sendall(whole[:at])
                    k.shutdown(socket.SHUT_WR)
                    got = read_answer(k)
                c(got == 'closed' or (isinstance(got, dict) and got.get('status') == 'error'), f'closed {where}', got)
                # silent there
                t0 = time.monotonic()
                got = e.raw(whole[:at], wait=10)
                took = time.monotonic() - t0
                r = answer_of(got)
                c(r is not None and r.get('code') == 'timeout' and not got.endswith(b'(still open)'), f'silent {where}: timeout', got[:100])
                c(0.9 * limit <= took < limit + 3 * self.a.slow, f'silent {where}: after the pause limit', round(took, 2))
            t0 = time.monotonic()
            got = e.raw(b'', wait=10)
            took = time.monotonic() - t0
            r = answer_of(got)
            c(r is not None and r.get('code') == 'timeout' and 0.9 * limit <= took < limit + 3 * self.a.slow,
              'a connection that says nothing is told and closed after the limit', (got[:100], took))
            # a request whose recognition takes longer than the limit is answered: an engine of its own with a fixed
            # short limit, so that the recognition is surely the longer one also on a slow sanitizer build
            with self.engine('cut-long', extra=['--io-limit-ms', '500']) as short_limit:
                long = np.resize(self.clip, 40 * SAMPLE_RATE)
                t0 = time.monotonic()
                r = short_limit.transcribe(long, beam_size=5)
                took = time.monotonic() - t0
            c.same(r.get('status') if isinstance(r, dict) else r, 'ok', 'a recognition longer than the pause limit')
            c(took > 0.5, 'it did take longer than the limit (else this proves nothing)', round(took, 2))
            # pauses shorter than the limit between the parts are waited out
            with e.connect() as k:
                for part in (whole[:4], whole[4:4 + n], whole[4 + n:]):
                    k.sendall(part)
                    time.sleep(0.6 * limit)
                got = read_answer(k)
                c.same(got.get('status') if isinstance(got, dict) else got, 'ok', 'a pause shorter than the limit after each part')
            # a header sent one byte at a time, each within the pause limit: the header's own deadline ends it while
            # the caller is still sending
            import select
            t0 = time.monotonic()
            capped = False
            with e.connect() as k:
                got = b''
                try:
                    k.sendall(whole[:4])         # the length at once: it is the header's deadline that is meant
                    for i in range(4, 4 + n):
                        if select.select([k], [], [], 0)[0]:
                            break                # the engine has answered
                        k.sendall(whole[i:i + 1])
                        time.sleep(0.3 * limit)
                        if time.monotonic() - t0 > 5 * limit:
                            capped = True
                            break
                except (BrokenPipeError, ConnectionResetError):
                    pass                # the engine gave up first: its answer is still there to read
                took = time.monotonic() - t0
                try:
                    got = read_answer(k)
                except ConnectionResetError:
                    got = 'reset'
            r = got if isinstance(got, dict) else answer_of(got) if isinstance(got, bytes) else None
            c(r is not None and r.get('code') == 'timeout' and not capped and took < 3 * limit,
              'a header a byte at a time: timeout by its own deadline, while it still comes',
              (got if not isinstance(got, bytes) else got[:60], round(took, 1), capped))
            # but short pauses that add up beyond the limit inside one part are not: a byte now and then holds no
            # connection for ever
            t0 = time.monotonic()
            with e.connect() as k:
                k.sendall(whole[:4 + n])
                try:
                    for i in range(4 + n, len(whole), 1000):
                        k.sendall(whole[i:i + 1000])
                        time.sleep(0.3 * limit)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                try:
                    got = read_answer(k)
                except ConnectionResetError:
                    got = 'reset'
            r = got if isinstance(got, dict) else answer_of(got) if isinstance(got, bytes) else None
            c(r is not None and r.get('code') == 'timeout', 'short pauses that add up: timeout', got if not isinstance(got, bytes) else got[:100])
            c(time.monotonic() - t0 < 3 * limit + 3 * self.a.slow, 'short pauses that add up: ended soon', round(time.monotonic() - t0, 2))
            self.alive(e, 'cuts')

    def testing_build(self):
        with self.engine('probe-testing') as e:
            return bool(e.ask({'op': 'info'}).get('testing'))

    def rss_kb(self, pid):
        with open(f'/proc/{pid}/status') as f:
            return next(int(line.split()[1]) for line in f if line.startswith('VmRSS:'))

    def case_memory(self):
        """Memory for the sound follows the bytes that come, not the header's claim; running out is an answer."""
        c, slow = self.check, self.a.slow
        with self.engine('memory', extra=['--io-limit-ms', str(int(3000 * slow))]) as e:
            before = self.rss_kb(e.proc.pid)
            held = []
            claim = 30 * 60 * SAMPLE_RATE           # 30 min: 115 MB of floats each, were it taken on the claim
            for _ in range(K):
                k = e.connect()
                k.sendall(frame({**PROGRAM, 'samples': claim}, np.zeros(SAMPLE_RATE, dtype=np.int16)))
                held.append(k)
            time.sleep(1.0 * slow)
            grown = self.rss_kb(e.proc.pid) - before
            c(grown < 64 * 1024, f'{K} headers of 30 min and 1 s of sound: memory for what came only', f'{grown} kB')
            for k in held:
                k.close()
        if not self.testing_build():
            c.skip('memory that runs out', 'not a build for the tests')
            return
        with self.engine('memory-out', env={'WHISPERNIB_ENGINE_TEST_FAIL_ALLOC_SAMPLES': '1000'}) as e:
            r = e.transcribe(self.short[:2000])
            c.same((r.get('status'), r.get('code'), r.get('error')), ('error', 'failed', 'memory ran out'),
                   'memory that runs out in a request: an answer')
            c.same(e.transcribe(self.short[:800]).get('status'), 'ok', 'and the engine goes on')
            c.same(e.proc.poll(), None, 'it lives')

    def case_ending(self):
        """The end within the program's second: no wait for a caller that does not read, the socket file goes at
        every end, a dead file at the path is a taken path."""
        c, slow = self.check, self.a.slow
        testing = self.testing_build()
        long = np.resize(self.clip, 120 * SAMPLE_RATE)
        # under tsan a clip of 40 s (two windows of the tiny model, an answer of 7 kB) and the smallest send buffer,
        # which the kernel makes 4.6 kB: the answer is still larger than what the socket holds. 20 s makes one window
        # and 2.9 kB, which fits and proves nothing (measured for #465 step 3)
        answer_sound = np.resize(self.clip, 40 * SAMPLE_RATE) if self.tsan else long
        sndbuf, larger = ('1024', 6000) if self.tsan else ('4096', 12000)
        big = {**PROGRAM, 'char_probs': True, 'beam_size': 1, 'best_of': 1, 'samples': len(answer_sound)}
        if not testing:
            c.skip('a caller that does not read', 'not a build for the tests (needs a small send buffer)')
        else:
            env = {'WHISPERNIB_ENGINE_TEST_SNDBUF': sndbuf}
            for when in ('SIGTERM', 'write limit'):
                limit = 30.0 if when == 'SIGTERM' else 1.0 * slow
                with self.engine('ending-' + when.replace(' ', '-'), env=env,
                                 extra=['--io-limit-ms', str(int(1000 * limit))]) as e:
                    t0 = time.monotonic()
                    size = len(json.dumps(e.ask(big, answer_sound, timeout=300)))
                    took = time.monotonic() - t0
                    c(size > larger, f'{when}: the answer is larger than the send buffer (control)', size)
                    k = e.connect(600)
                    k.sendall(frame(big, answer_sound))
                    time.sleep(2 * took + 1.0 * slow)      # the recognition is over, the answer waits for us
                    if when == 'SIGTERM':
                        t0 = time.monotonic()
                        e.proc.send_signal(signal.SIGTERM)
                        try:
                            code = e.proc.wait(60 * slow)
                        except subprocess.TimeoutExpired:
                            code = 'still there'
                        took_end = time.monotonic() - t0
                        c.same(code, EXIT['ok'], 'SIGTERM with an answer nobody reads: in order')
                        c(took_end < 0.9 * slow, 'and within the program\'s second', round(took_end, 2))
                    else:
                        time.sleep(limit + 2.0 * slow)
                        got = b''
                        k.settimeout(5)
                        try:
                            while part := k.recv(1 << 16):
                                got += part
                        except OSError:
                            pass
                        n = struct.unpack('<I', got[:4])[0] if len(got) >= 4 else -1
                        c(0 < len(got) < 4 + n, 'a caller that does not read is cut off after the limit', (len(got), n))
                    k.close()
        # the socket file goes at every end
        for name, signals, want in (('second-sigterm', (signal.SIGTERM, signal.SIGTERM), EXIT['second']),
                                    ('sighup', (signal.SIGHUP,), EXIT['ok']),
                                    ('sigquit', (signal.SIGQUIT,), EXIT['second'])):
            with self.engine('ending-' + name) as e:
                k = e.connect(600)
                k.sendall(frame({**PROGRAM, 'samples': len(long), 'beam_size': 5}, long))
                end = time.monotonic() + 30 * slow
                while 'transcribe:' not in e.log() and time.monotonic() < end:
                    time.sleep(0.01)
                for sig in signals:
                    e.proc.send_signal(sig)
                    time.sleep(0.002)
                try:
                    code = e.proc.wait(30 * slow)
                except subprocess.TimeoutExpired:
                    code = 'still there'
                c.same(code, want, f'{name} during a recognition: exit code')
                c(not os.path.exists(e.path), f'{name}: the socket file is gone')
                k.close()
        # a dead socket file at the path (an engine killed before): the path is taken, the program draws a new one
        folder = tempfile.mkdtemp(prefix='dead-', dir=self.sockets)
        os.chmod(folder, 0o700)
        path = os.path.join(folder, 'e.sock')
        dead = socket.socket(socket.AF_UNIX)
        dead.bind(path)
        dead.close()
        e = self.engine('ending-dead-file', folder=folder, path=path, wait=False)
        try:
            code = e.proc.wait(60 * slow)
        except subprocess.TimeoutExpired:
            code = 'still there'
        e.stop()
        c.same(code, EXIT['taken'], 'a dead socket file at the path: exit 7, taken')
        c(os.path.exists(path), 'the dead file is not the engine\'s to remove')

    def case_rules_of_test_builds(self):
        """What only a build for the tests can show: the folder's owner, the socket's first mode."""
        c, slow = self.check, self.a.slow
        if not self.testing_build():
            c.skip('owner and first mode', 'not a build for the tests')
            return
        e = self.engine('owner', env={'WHISPERNIB_ENGINE_TEST_OWNER_UID': str(os.getuid() + 1)}, wait=False)
        try:
            code = e.proc.wait(60 * slow)
        except subprocess.TimeoutExpired:
            code = 'still there'
        e.stop()
        c.same(code, EXIT['folder'], 'a folder of another user: exit 5')
        c('belongs to another user' in e.log(), 'the log says why', e.log()[-200:])
        # the socket is 0600 from its first moment, also under umask 0: watched during a pause after bind
        e = Engine(self, 'umask', env={'WHISPERNIB_ENGINE_TEST_BIND_PAUSE_MS': str(int(1500 * slow))}, wait=False,
                   preexec=lambda: os.umask(0))
        modes = set()
        end = time.monotonic() + 120 * slow
        while time.monotonic() < end and e.proc.poll() is None and 'ready' not in e.log():
            try:
                modes.add(os.lstat(e.path).st_mode & 0o777)
            except FileNotFoundError:
                pass
            time.sleep(0.005)
        e.stop()
        c.same(modes, {0o600}, 'the socket\'s mode from its first moment, under umask 0')

    def case_params(self):
        """Every member of whisper_full_params for the program's requests, against README's table (a build for the
        tests prints them): a changed default is red without a long comparison of texts."""
        c = self.check
        if not self.testing_build():
            c.skip('params', 'not a build for the tests')
            return
        fixed = {'strategy': None, 'offset_ms': '0', 'duration_ms': '0', 'translate': '0', 'no_context': '1',
                 'no_timestamps': '0', 'single_segment': '0', 'print_special': '0', 'print_progress': '1',
                 'print_realtime': '0', 'print_timestamps': '1', 'thold_pt': '0.00999999978', 'thold_ptsum': '0.00999999978',
                 'max_len': '60', 'split_on_word': '0', 'max_tokens': '0', 'debug_mode': '0', 'audio_ctx': '0',
                 'tdrz_enable': '0', 'suppress_regex': '0', 'prompt_tokens': '0', 'prompt_n_tokens': '0',
                 'detect_language': '0', 'suppress_blank': '1', 'max_initial_ts': '1', 'length_penalty': '-1',
                 'entropy_thold': '2.4000001', 'logprob_thold': '-1', 'no_speech_thold': '0.600000024', 'patience': '-1',
                 'new_segment_callback': '0', 'progress_callback': '1', 'encoder_begin_callback': '0',
                 'abort_callback': '1', 'logits_filter_callback': '0', 'grammar_rules': '0', 'n_grammar_rules': '0',
                 'i_start_rule': '0', 'grammar_penalty': '100', 'vad_max_speech_duration_s': '3.40282347e+38',
                 'vad_samples_overlap': '0.100000001', 'n_threads': '2'}
        prompt, start = PROGRAM['prompt'], ' 以下是繁體中文的句子。'
        vad = self.a.vad
        requests = [
            ('dictation', {**PROGRAM, 'start_prompt': start, **VAD},
             {'strategy': '1', 'n_max_text_ctx': '224', 'token_timestamps': '0', 'initial_prompt_bytes': str(len(prompt.encode())),
              'carry_initial_prompt': '1', 'start_prompt_bytes': str(len(start.encode())), 'language': 'zh',
              'suppress_nst': '1', 'temperature': '0', 'temperature_inc': '0.200000003', 'best_of': '5', 'beam_size': '5',
              'vad': '1', 'vad_model_path_bytes': str(len(vad.encode())), 'vad_threshold': '0.5',
              'vad_min_speech_duration_ms': '0', 'vad_min_silence_duration_ms': '2000', 'vad_speech_pad_ms': '400'}),
            ('transcript', {**{k: v for k, v in PROGRAM.items() if k != 'prompt'}, 'format': 'segments', 'language': 'auto',
                            'max_context': 0, 'suppress_nst': False},
             {'strategy': '1', 'n_max_text_ctx': '0', 'token_timestamps': '1', 'initial_prompt_bytes': '0',
              'carry_initial_prompt': '0', 'start_prompt_bytes': '0', 'language': 'auto', 'suppress_nst': '0',
              'temperature': '0', 'temperature_inc': '0.200000003', 'best_of': '5', 'beam_size': '5', 'vad': '0',
              'vad_model_path_bytes': str(len(vad.encode())), 'vad_threshold': '0.5', 'vad_min_speech_duration_ms': '250',
              'vad_min_silence_duration_ms': '100', 'vad_speech_pad_ms': '30'}),
            ('prompt count', {'op': 'transcribe', 'language': 'zh', 'prompt': 'abc', 'max_context': 2, 'beam_size': 1,
                              'best_of': 1, 'temperature': 0.0, 'temperature_inc': 0.0, 'vad': False},
             {'strategy': '0', 'n_max_text_ctx': '2', 'token_timestamps': '0', 'initial_prompt_bytes': '3',
              'carry_initial_prompt': '1', 'start_prompt_bytes': '0', 'language': 'zh', 'suppress_nst': '0',
              'temperature': '0', 'temperature_inc': '0', 'best_of': '1', 'beam_size': '1', 'vad': '0',
              'vad_model_path_bytes': str(len(vad.encode())), 'vad_threshold': '0.5', 'vad_min_speech_duration_ms': '250',
              'vad_min_silence_duration_ms': '100', 'vad_speech_pad_ms': '30'}),
        ]
        pcm = self.short[:SAMPLE_RATE].copy()
        pcm[0] = 16384
        with self.engine('params', env={'WHISPERNIB_ENGINE_TEST_DUMP_PARAMS': '1'}) as e:
            loaded = dict(kv.split('=', 1) for kv in re.search(r'params (use_gpu=.*)', e.log()).group(1).split())
            c.same(loaded, {'use_gpu': '0', 'gpu_device': '0', 'flash_attn': '1', 'dtw_token_timestamps': '0'},
                   'whisper_context_params')
            for name, header, want in requests:
                before = len(e.log())
                r = e.ask({**header, 'samples': len(pcm)}, pcm)
                c.same(r.get('status'), 'ok', f'{name}: answered')
                got = {}
                for line in re.findall(r'whispernib-engine: params (.*)', e.log()[before:]):
                    got.update(kv.split('=', 1) for kv in line.split())
                expected = {**fixed, **want}
                c.same(len([k for k in got if k != 'sample0']), 59, f'{name}: every member printed (control)')
                wrong = {k: (got.get(k), v) for k, v in expected.items() if v is not None and got.get(k) != v}
                c.same(wrong, {}, f'{name}: every member as the table says')
                c.same(got.get('sample0'), '0.5', f'{name}: a sample of 16384 is 0.5 (the scale 2^-15)')
        # the stream's own parameters (whisper-server's stream-routes.h: -t threads, decode on, the rest the library's)
        with self.engine('params-stream', adapter=self.a.adapter, env={'WHISPERNIB_ENGINE_TEST_DUMP_PARAMS': '1'}) as e:
            m = re.search(r'params stream (.*)', e.log())
            got = dict(kv.split('=', 1) for kv in m.group(1).split()) if m else {}
            c.same(got, {'n_threads': '2', 'decode': '1', 'cut_after': '24', 'decode_pad': '50', 'decode_empty': '1',
                         'auto_cut': '1'}, 'the stream\'s parameters')
        # an English-only model is told English, whatever the request says
        en = os.path.join(self.tmp, 'english-only.bin')
        vocabulary = tiny_model.read_vocabulary(os.path.join(os.path.dirname(self.a.vad), 'for-tests-ggml-tiny.en.bin'))
        tiny_model.write_model(en, vocabulary, 9)
        with self.engine('params-en', model=en, env={'WHISPERNIB_ENGINE_TEST_DUMP_PARAMS': '1'}) as e:
            before = len(e.log())
            c.same(e.ask({**PROGRAM, 'samples': len(pcm)}, pcm).get('status'), 'ok', 'English-only: answered')
            c(re.search(r'params .*language=en ', e.log()[before:]) is not None, 'English-only model: the language is en',
              re.findall(r'language=\S+', e.log()[before:]))

    def case_fuzz(self):
        """Headers made at random from fixed seeds, above all long texts in every field: each gets an answer or a
        closed connection, and the engine lives on (the second reader's fuzz ended b51dc0db after 65 requests)."""
        c, slow = self.check, self.a.slow
        names = [k for k in PROGRAM] + ['samples', 'format', 'start_prompt', 'vad_threshold', 'vad_min_speech_duration_ms',
                                        'vad_min_silence_duration_ms', 'vad_speech_pad_ms', 'char_probs', 'x', 'language']
        lengths = (0, 1, 3, 64, 1000, 1023, 1024, 1025, 4096, 70000)

        def text(rnd):
            alphabet = rnd.choice(('abc', 'zh語', '\x00\x01\n"\\', 'é😀\ufffd', '%s%n%d'))
            return ''.join(rnd.choice(alphabet) for _ in range(rnd.choice(lengths)))

        def value(rnd):
            kind = rnd.randrange(8)
            return [lambda: rnd.randrange(-2**40, 2**40), lambda: rnd.choice((-1, 0, 1, 8, 224, 2**31, 2**63)),
                    lambda: rnd.uniform(-2, 2), lambda: text(rnd), lambda: rnd.choice((True, False, None)),
                    lambda: [text(rnd)], lambda: {text(rnd)[:10]: 1}, lambda: 'auto'][kind]()

        with self.engine('fuzz', extra=['--io-limit-ms', str(int(1000 * slow))]) as e:
            sent = answered = 0
            for seed in (1, 2, 3, 465):
                rnd = random.Random(seed)
                for _ in range(40):
                    header = dict(PROGRAM)
                    for _ in range(rnd.randrange(1, 4)):
                        key = rnd.choice(names) if rnd.random() < 0.8 else text(rnd)
                        header[key] = value(rnd)
                    n = rnd.choice((0, 1, 160, 1600))
                    header.setdefault('samples', n)
                    pcm = np.zeros(max(0, min(n, 4000)), dtype=np.int16)
                    got = e.raw(frame(header, pcm), wait=30)
                    sent += 1
                    answered += answer_of(got) is not None
                    if e.proc.poll() is not None:
                        break
                if e.proc.poll() is not None:
                    break
            c.same(e.proc.poll(), None, f'the engine lives after {sent} random headers')
            c(answered >= sent * 0.9, 'nearly all got an answer (the rest: a timeout of less sound than said)', (answered, sent))
            if e.proc.poll() is None:
                self.alive(e, 'fuzz')
        if not self.a.adapter:
            c(False, 'fuzz: --adapter is needed for the preview\'s operations')
            return
        # the preview's operations (#465 step 3): each of them with 1 to 3 fields replaced, on an engine whose take is
        # real, so that a right number also comes now and then
        ops = ('begin', 'reset', 'cancel', 'feed', 'info', 'transcribe', 'load', '')
        with self.engine('fuzz-preview', adapter=self.a.adapter, extra=['--io-limit-ms', str(int(1000 * slow))]) as e:
            sent = answered = 0
            e.op('begin')
            for seed in (11, 12, 13, 466):
                rnd = random.Random(seed)
                for _ in range(40):
                    n = rnd.choice((0, 1, 160, 1600, MAX_FEED, MAX_FEED + 1))
                    header = rnd.choice(({'op': 'begin'}, {'op': 'reset'}, {'op': 'cancel', 'take': e.take},
                                         {'op': 'feed', 'take': e.take, 'samples': n}))
                    header = dict(header)
                    for _ in range(rnd.randrange(1, 4)):
                        kind = rnd.random()
                        key = rnd.choice(('op', 'take', 'samples')) if kind < 0.7 else rnd.choice(names) if kind < 0.9 else text(rnd)
                        header[key] = rnd.choice(ops) if key == 'op' and rnd.random() < 0.5 else (
                            rnd.choice((e.take, e.take - 1, e.take + 1, 0, 2**63 - 1, 2**63, -e.take))
                            if key == 'take' and rnd.random() < 0.5 else value(rnd))
                    said = header.get('samples')
                    pcm = np.zeros(said if type(said) is int and 0 <= said <= 4000 else 0, dtype=np.int16)
                    got = e.raw(frame(header, pcm), wait=30)
                    r = answer_of(got)
                    sent += 1
                    answered += r is not None
                    if isinstance(r, dict) and 'take' in r and r.get('status') == 'ok' and header.get('op') in ('begin', 'reset'):
                        e.take = r['take']
                    if e.proc.poll() is not None:
                        break
                if e.proc.poll() is not None:
                    break
            c.same(e.proc.poll(), None, f'the engine lives after {sent} random preview headers')
            c(answered >= sent * 0.9, 'nearly all got an answer (preview)', (answered, sent))
            if e.proc.poll() is None:
                e.op('begin')
                r = e.feed(self.clip[:5 * SAMPLE_RATE])
                c.same((r.get('status'), len(r.get('steps', []))), ('ok', 1), 'after that a take runs its steps')

    def case_rights(self):
        """Every caller's uid is the engine's. The tests run as one user: only a build for the tests (CMake option
        WHISPERNIB_ENGINE_TESTING, `info.testing`) reads the switch that makes this user a stranger; the shipped build
        must ignore it."""
        c = self.check
        with self.engine('rights-control') as e:
            info = e.ask({'op': 'info'})
            c.same(info.get('status'), 'ok', 'control: this user is answered')
            c.same(oct(os.stat(e.folder).st_mode & 0o777), '0o700', 'control: the folder of the test is 0700')
        testing = info.get('testing')
        c(isinstance(testing, bool), 'info says whether it is a build for the tests', info.get('testing'))
        version = subprocess.run([self.a.engine, '--version'], capture_output=True, text=True).stdout
        c(version.startswith('whispernib-engine ') and (('for the tests' in version) == bool(testing)),
          '--version says the same', version)
        with self.engine('rights', env={'WHISPERNIB_ENGINE_TEST_PEER_UID': str(os.getuid() + 1)}) as e:
            got = e.raw(frame({'op': 'info'}), wait=5)
            if testing:
                c.same(got, b'', 'a caller of another user gets nothing')
                c(f'refused a caller of another user (uid {os.getuid()})' in e.log(), 'the log says it')
            else:
                c((answer_of(got) or {}).get('status') == 'ok', 'the shipped build ignores the test switch', got[:100])

    def case_connections(self):
        """K connections at once; the next one waits until one ends. A silent one ends after the pause limit."""
        c, slow = self.check, self.a.slow
        limit = 4.0 * slow
        with self.engine('connections', extra=['--io-limit-ms', str(int(1000 * limit))]) as e:
            for held in (K - 1, K):
                silent = [e.connect() for _ in range(held)]
                time.sleep(0.2 * slow)              # taken by the engine's threads
                box = {}

                def ask():
                    t0 = time.monotonic()
                    box['r'] = e.ask({'op': 'info'})
                    box['t'] = time.monotonic() - t0
                t = threading.Thread(target=ask)
                t.start()
                t.join(1.0 * slow)
                if held < K:
                    c(not t.is_alive() and box.get('r', {}).get('status') == 'ok', f'{held} silent: the next is answered at once', box)
                else:
                    c(t.is_alive(), f'{held} silent: the next one waits')
                    silent.pop().close()
                    t.join(2.0 * slow)
                    c(not t.is_alive() and box.get('r', {}).get('status') == 'ok', 'one of them closes: the waiting one is answered', box)
                for k in silent:
                    k.close()
                t.join(limit + 5 * slow)
            # the pause limit frees a connection held by a silent caller
            silent = [e.connect() for _ in range(K)]
            t0 = time.monotonic()
            r = e.ask({'op': 'info'}, timeout=limit + 10)
            took = time.monotonic() - t0
            c.same(r.get('status'), 'ok', 'K silent callers: the next is answered once the limit ends one')
            c(0.8 * limit <= took < limit + 3 * slow, 'after the pause limit', round(took, 2))
            for k in silent:
                got = b''
                try:
                    got = k.recv(1 << 16)
                except OSError:
                    pass
                c(answer_of(got) and answer_of(got).get('code') == 'timeout', 'a silent caller is told', got[:100])
                k.close()

    def case_lifeline(self):
        """The end of standard input ends the engine at once, also in the middle of a recognition."""
        c, slow = self.check, self.a.slow
        for busy in (False, True):
            with self.engine(f'lifeline-{busy}') as e:
                if busy:
                    long = np.resize(self.clip, 120 * SAMPLE_RATE)
                    k = e.connect(600)
                    k.sendall(frame({**PROGRAM, 'samples': len(long), 'beam_size': 5}, long))
                    end = time.monotonic() + 30 * slow
                    while 'transcribe:' not in e.log() and time.monotonic() < end:
                        time.sleep(0.01)
                    time.sleep(0.3 * slow)
                    c(e.proc.poll() is None and 'transcribe:' in e.log(), 'a recognition runs (control)')
                t0 = time.monotonic()
                e.proc.stdin.close()
                e.proc.stdin = None
                try:
                    code = e.proc.wait(10 * slow)
                except subprocess.TimeoutExpired:
                    code = 'still running'
                took = time.monotonic() - t0
                c.same(code, EXIT['lifeline'], f'standard input closed{" during a recognition" if busy else ""}: exit code')
                c(took < 1.0 * slow, 'at once', round(took, 3))
                c(not os.path.exists(e.path), 'the socket is removed')
                if busy:
                    k.close()

    def case_signals(self):
        """Patch 0045: the first SIGTERM ends the engine in order, a second one at once; none is lost."""
        c, slow = self.check, self.a.slow
        # at once after the start, while the model loads
        e = self.engine('signals-loading', wait=False)
        time.sleep(0.05)
        e.proc.send_signal(signal.SIGTERM)
        try:
            code = e.proc.wait(60 * slow)
        except subprocess.TimeoutExpired:
            code = 'still running'
        c.same(code, EXIT['ok'], 'a signal while the model loads is not lost')
        c('ready' not in e.log(), 'it never said ready')
        e.stop()
        for ms in (0, 5, 15, 30, 60):
            with self.engine(f'signals-{ms}') as e:
                e.proc.send_signal(signal.SIGTERM)
                time.sleep(ms / 1000)
                if e.proc.poll() is None:
                    e.proc.send_signal(signal.SIGTERM)
                try:
                    code = e.proc.wait(5 * slow)
                except subprocess.TimeoutExpired:
                    code = 'still there'
                c(code in (0, 1), f'two signals, {ms} ms apart: it ends by itself', code)
        long = np.resize(self.clip, 120 * SAMPLE_RATE)
        for second in (False, True):
            with self.engine(f'signals-busy-{second}') as e:
                k = e.connect(600)
                k.sendall(frame({**PROGRAM, 'samples': len(long), 'beam_size': 5}, long))
                end = time.monotonic() + 30 * slow
                while 'transcribe:' not in e.log() and time.monotonic() < end:
                    time.sleep(0.01)
                time.sleep(0.3 * slow)
                t0 = time.monotonic()
                e.proc.send_signal(signal.SIGTERM)
                if second:
                    time.sleep(0.005)
                    e.proc.send_signal(signal.SIGTERM)
                try:
                    code = e.proc.wait(10 * slow)
                except subprocess.TimeoutExpired:
                    code = 'still there'
                took = time.monotonic() - t0
                if second:
                    c.same(code, EXIT['second'], 'a second signal during a recognition: at once')
                else:
                    c.same(code, EXIT['ok'], 'a signal during a recognition: ends in order')
                    got = read_answer(k)
                    c(isinstance(got, dict) and got.get('code') == 'stopping', 'the caller is told', got)
                    c('a recognition was given up' in e.log(), 'the recognition was given up, not finished')
                c(took < 5 * slow, 'soon', round(took, 2))
                k.close()

    def case_two(self):
        """Two engines at once, in one folder; a third one at a path that is taken."""
        c = self.check
        with self.engine('two-a') as a:
            with self.engine('two-b', folder=a.folder, path=os.path.join(a.folder, 'b.sock')) as b:
                c(a.up and b.up, 'two engines start')
                ra, rb = a.transcribe(self.short), b.transcribe(self.short)
                c(ra.get('status') == rb.get('status') == 'ok' and ra == rb, 'both answer, the same', (ra, rb))
                third = self.engine('two-c', folder=a.folder, path=a.path, wait=False)
                c.same(third.proc.wait(60 * self.a.slow), EXIT['taken'], 'a third at the path of the first: taken')
                third.stop()
                c.same(a.ask({'op': 'info'}).get('status'), 'ok', 'the first one still answers')

    def case_queue(self):
        """First come, first served, one recognition at a time; one whose caller leaves is given up, also while it
        waits (whisper-server's rule, patch 0032)."""
        c, slow = self.check, self.a.slow
        left = 'the caller left: its recognition was given up'
        with self.engine('queue') as e:
            long = np.resize(self.clip, 120 * SAMPLE_RATE)
            gone = [e.connect(600), e.connect(600)]
            for k in gone:                          # one that runs, and one that waits behind it
                k.sendall(frame({**PROGRAM, 'samples': len(long), 'beam_size': 5}, long))
                time.sleep(0.3 * slow)
            answered = []

            def ask(name):
                answered.append((name, e.transcribe(self.short).get('status')))
            t = threading.Thread(target=ask, args=('a',))
            t.start()
            time.sleep(0.3 * slow)
            c.same(e.ask({'op': 'info'}).get('status'), 'ok', 'info is answered while recognitions wait')
            u = threading.Thread(target=ask, args=('b',))
            u.start()
            time.sleep(0.3 * slow)
            c.same(answered, [], 'all of them wait (else the case proves nothing)')
            for k in gone:
                k.close()
            t.join(120 * slow)
            u.join(120 * slow)
            c.same(answered, [('a', 'ok'), ('b', 'ok')], 'first come, first served')
            end = time.monotonic() + 10 * slow
            while e.log().count(left) < 2 and time.monotonic() < end:
                time.sleep(0.05)
            c.same(e.log().count(left), 2, 'the recognitions of the callers that left are given up')

    def case_threads(self):
        """Patch 0032: every recognition computes on a thread that ends with it, so their number does not grow."""
        c = self.check
        with self.engine('threads') as e:
            def threads():
                counts = []
                for _ in range(20):
                    counts.append(len(os.listdir(f'/proc/{e.proc.pid}/task')))
                    time.sleep(0.01)
                return min(counts)
            seen = []
            for _ in range(6):
                c.same(e.transcribe(self.short).get('status'), 'ok', 'a recognition')
                seen.append(threads())
            c(max(seen) == seen[0], 'the number of threads does not grow with the requests', seen)

    def case_fields(self):
        """A prompt or start_prompt above 64 KiB: its last 64 KiB are used, cut at the start of a character (patches
        0037, 0039); the log says it once and holds none of it."""
        c = self.check
        words = '、'.join(f'專有名詞{i:05d}號' for i in range(6000))
        data = words.encode()
        cut = len(data) - 65536
        c((data[cut] & 0xC0) == 0x80, 'the cut falls inside a character (else this part proves nothing)', cut)
        while (data[cut] & 0xC0) == 0x80:
            cut += 1
        last = data[cut:].decode()
        with self.engine('fields') as e:
            for field, line in (('prompt', 'a prompt is longer'), ('start_prompt', 'a start_prompt is longer')):
                def ask(text):
                    return e.transcribe(self.short, format='segments', **{field: text})
                before = len(e.log())
                long_answer = ask(words)
                c.same(long_answer.get('status'), 'ok', f'a {field} of {len(data)} bytes')
                c.same(long_answer, ask(last), f'a long {field} gives the answer of its last 64 KiB alone')
                c(ask(words.split('、')[0]) != long_answer, f'{field}: a short one gives another answer (control)')
                c.same(e.log()[before:].count(line), 1, f'{field}: the log says it once')
                ask(words)
                c.same(e.log()[before:].count(line), 1, f'{field}: and not again')
                c(words[:20] not in e.log() and last[-20:] not in e.log(), f'{field}: the log holds none of it')
            plain = {k: v for k, v in PROGRAM.items() if k != 'prompt'}
            a = e.ask({**plain, 'samples': len(self.short)}, self.short)
            b = e.ask({**plain, 'prompt': '', 'samples': len(self.short)}, self.short)
            c.same(a, b, 'an empty prompt is no prompt')
            # an English-only model is told English (whisper-server's rule): the tiny model is multilingual, so only
            # the request is checked here; design.md section 7
            c.same(e.transcribe(self.short, language='auto').get('status'), 'ok', 'language auto')

    def case_tokens(self):
        """The engine cuts a prompt into as many tokens as the program counts (patch 0016, as wcpp_server_test)."""
        c = self.check
        with open(TOKEN_TABLE, encoding='utf-8') as f:
            cases = json.load(f)['cases']
        model = os.path.join(self.tmp, 'tokens-model.bin')
        model_with_the_vocabulary(self.a.model, model)
        vocabulary = whispercpp_tokens.read_vocabulary(model)
        silence = np.zeros(SAMPLE_RATE, dtype=np.int16)
        with self.engine('tokens', model=model) as e:
            c('whisper_model_load: prompt tokenizer = bpe' in e.log(), 'the engine says how it cuts a prompt')
            asked, wrong = 0, []
            for text, ids in cases:
                want = whispercpp_tokens.count_tokens(vocabulary, text)
                if want < 2:
                    continue
                before = len(e.log())
                r = e.ask({'op': 'transcribe', 'samples': len(silence), 'language': 'zh', 'prompt': text, 'max_context': 2,
                           'beam_size': 1, 'best_of': 1, 'temperature': 0.0, 'temperature_inc': 0.0, 'vad': False}, silence)
                found = _TOO_LONG.search(e.log()[before:])
                got = int(found.group(1)) if r.get('status') == 'ok' and found else None
                asked += 1
                if got != want:
                    wrong.append((text[:40], got, want))
            c(asked > 30, 'prompts were counted', asked)
            c.same(wrong, [], "the engine's counts and the program's")

    def case_start_prompt(self):
        """start_prompt (#315): the first window reads it behind the prompt, no later one does. The tiny model's text
        is another one for each length of a prompt, so equal texts mean prompts of equal length. Unlike
        wcpp_server_test's case the time stamps stay on: the engine has no no_timestamps."""
        c = self.check
        pcm = np.resize(self.clip, 40 * SAMPLE_RATE)
        words, start = PROGRAM['prompt'], ' 你好，今天。'
        model = os.path.join(self.tmp, 'start-prompt-model.bin')
        model_with_the_vocabulary(self.a.model, model)
        vocabulary = whispercpp_tokens.read_vocabulary(model)
        count = lambda text: whispercpp_tokens.count_tokens(vocabulary, text)   # noqa: E731
        only_prompt = count(words) + 1

        def ask(e, prompt, start=None, **more):
            # no fallback: a retry at 0.6 reads no prompt at all, and the tiny model's first try can fail its
            # thresholds. The text format has one line for each window (the tiny model writes no time stamps)
            fields = dict(PROGRAM, format='text', temperature_inc=0.0, prompt=prompt, **more)
            if start is not None:
                fields['start_prompt'] = start
            r = e.ask({**fields, 'samples': len(pcm)}, pcm)
            c.same(r.get('status'), 'ok', 'a request of 40 s')
            return r.get('text', '').split('\n')[:-1]

        with self.engine('start-prompt', model=model) as e:
            for room in (224, only_prompt):
                c.same(ask(e, words, '', max_context=room), ask(e, words, max_context=room), f'an empty field is no field ({room})')
            plain = ask(e, words, max_context=only_prompt)
            both = ask(e, words, start, max_context=only_prompt)
            joined = ask(e, words + start, max_context=224)
            c.same((len(plain), len(both)), (2, 2), 'two windows (control)')
            c(plain[0] != both[0], 'the field changes the first window')
            c.same(both[0], joined[0], 'the first window reads the prompt and then the field, whatever max_context is')
            c.same(both[1:], plain[1:], 'the later windows do not read the field')
            before = len(e.log())
            ask(e, words, start * 60, max_context=only_prompt)
            found = re.search(r'start prompt is cut to its last (\d+) of (\d+) tokens', e.log()[before:])
            c.same(found and (int(found[1]), int(found[2])), (223 - count(words), count(start * 60)),
                   'a long one keeps its end, in what the prompt leaves of 223 tokens')

    def case_detection(self):
        """Patch 0028 through the engine: the voice detection hears the 64 samples before each window."""
        c = self.check
        vad = os.path.join(self.tmp, 'detection-vad.bin')
        tiny_model.write_voice_detection(vad, always=False)
        pcm = np.zeros(6 * SAMPLE_RATE, dtype=np.int16)
        first, last = 50, 130
        for window in range(first, last + 1):
            pcm[512 * window + 448:512 * (window + 1)] = 16000
        with self.engine('detection', vad=vad) as e:
            r = e.ask({'op': 'transcribe', 'samples': len(pcm), 'beam_size': 1, 'best_of': 1, 'temperature_inc': 0.0,
                       'vad': True, 'vad_min_silence_duration_ms': 100, 'vad_speech_pad_ms': 0}, pcm)
            c.same(r.get('status'), 'ok', 'a request with the voice detection')
            kept = [(float(a), float(b)) for a, b in re.findall(r'Including segment \d+: ([\d.]+) - ([\d.]+)', e.log())]
        want = [(512 * (first + 1) / SAMPLE_RATE, 512 * (last + 2) / SAMPLE_RATE)]
        c(len(kept) == 1 and max(abs(x - y) for x, y in zip(kept[0], want[0])) < 0.05,
          'the windows after a loud end are speech', (kept, want))
        with self.engine('detection-none', vad=None) as e:
            self.refused(e, frame({**PROGRAM, **VAD, 'samples': 10}, np.zeros(10)), 'vad', 'vad without a voice detection model')

    def case_windows(self):
        """Patch 0029 through the engine: after the voice detection a window that stops early begins the next one
        where the text ended."""
        c = self.check
        vocabulary = tiny_model.read_vocabulary(self.a.model)
        begin = 50364 + (vocabulary[0] >= 51866)
        words = [(t, None) for t in range(6000, 6010)]
        vad = os.path.join(self.tmp, 'windows-vad.bin')
        tiny_model.write_voice_detection(vad, always=True)
        pcm = np.resize(self.clip, 40 * SAMPLE_RATE)
        fields = {**PROGRAM, **VAD, 'format': 'segments', 'prompt': '', 'max_context': 0, 'temperature_inc': 0.0}
        for name, said, ends in (('early', [(begin, None), *words, (begin + 900, None)], 18.0),
                                 ('no-end', [(begin, None), *words, (tiny_model.END_OF_TEXT, begin + 1350)], 27.0)):
            model = os.path.join(self.tmp, f'windows-{name}.bin')
            tiny_model.write_model(model, vocabulary, 7, said)
            with self.engine('windows-' + name, model=model, vad=vad) as e:
                for detection, want in ((True, [0.0, ends]), (False, [0.0, 30.0])):
                    r = e.ask({**fields, 'vad': detection, 'samples': len(pcm)}, pcm)
                    begins = [round(x['start'], 1) for x in r.get('segments', [])]
                    c.same(begins, want, f'{name}: where the windows begin, detection {detection}')

    def case_char_probs(self):
        """char_probs: one number for each code point, the lowest probability of the tokens that hold bytes of it. A
        character of three tokens gets one number; the tokens' own probabilities come from whisper-server's
        verbose_json (with --server)."""
        c = self.check
        with open(TOKENIZER, encoding='utf-8') as f:
            vocab = json.load(f)['model']['vocab']
        printable = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
        others = [b for b in range(256) if b not in printable]
        to_byte = {chr(b): b for b in printable} | {chr(256 + i): b for i, b in enumerate(others)}
        byte_token = {}
        for token, i in vocab.items():
            raw = bytes(to_byte[ch] for ch in token)
            if len(raw) == 1:
                byte_token[raw[0]] = i
        ni = '你'.encode()                              # three bytes, three tokens
        t1, t2, t3 = (byte_token[b] for b in ni)
        ascii_a, ascii_b = byte_token[ord('A')], byte_token[ord('b')]
        vocabulary = tiny_model.read_vocabulary(self.a.model)
        results = {}
        for name, said in (('first', [(ascii_a, None), (t1, ascii_b), (t2, None), (t3, None), (ascii_b, None)]),
                           ('middle', [(ascii_a, None), (t1, None), (t2, ascii_b), (t3, None), (ascii_b, None)])):
            base = os.path.join(self.tmp, f'probs-{name}-base.bin')
            model = os.path.join(self.tmp, f'probs-{name}.bin')
            tiny_model.write_model(base, vocabulary, 7, said)
            model_with_the_vocabulary(base, model)
            fields = {'op': 'transcribe', 'language': 'en', 'beam_size': 1, 'best_of': 1, 'temperature_inc': 0.0,
                      'char_probs': True}
            with self.engine('probs-' + name, model=model) as e:
                seg = e.ask({**fields, 'format': 'segments', 'samples': len(self.short)}, self.short)
                text = e.ask({**fields, 'format': 'text', 'samples': len(self.short)}, self.short)
                plain = e.ask({**{k: v for k, v in fields.items() if k != 'char_probs'}, 'format': 'text',
                               'samples': len(self.short)}, self.short)
            # both formats carry the text of the text format and its numbers, as whisper-server with patch 0047
            c(seg.get('text', '').startswith('A你b'), f'{name}: the text holds the split character (control)', seg.get('text'))
            c.same((seg.get('text'), seg.get('char_probs')), (text.get('text'), text.get('char_probs')),
                   f'{name}: segments and text give the same text and numbers')
            c(bool(seg.get('segments')) and 'char_probs' not in seg['segments'][0], f'{name}: the segments as without it')
            c.same(len(text.get('char_probs', [])), len(text.get('text', '')), f'{name}: one number for each code point')
            c(all(p is None for ch, p in zip(text['text'], text['char_probs']) if ch == '\n'), f'{name}: null at a line break')
            c(all(p is not None for ch, p in zip(text['text'], text['char_probs']) if ch != '\n'), f'{name}: a number elsewhere')
            c.same(plain.get('text'), text.get('text'), f'{name}: char_probs does not change the text')
            c('char_probs' not in plain, f'{name}: not there unless asked')
            results[name] = text.get('char_probs', [])[:3]
            if self.a.server:
                log = os.path.join(self.tmp, f'probs-{name}-server.log')
                self.logs.append(log)
                with Server(self.a.server, model, log, extra=['-t', '2', '-ng']) as s:
                    status, v = s.infer(self.short, [('response_format', 'verbose_json'), ('language', 'en'),
                                                     ('beam_size', '1'), ('best_of', '1'), ('temperature_inc', '0.00')])
                c.same(status, 200, f'{name}: whisper-server answers (control)')
                words = v['segments'][0]['words']
                c.same([w['word'] for w in words[:3]], ['A', '你', 'b'], f'{name}: whisper-server joins the split character')
                p_a, p_first, p_b = (w['probability'] for w in words[:3])
                got = text['char_probs'][:3]
                c.same((got[0], got[2]), (p_a, p_b), f'{name}: a character of one token has its probability')
                if name == 'first':
                    c.same(got[1], p_first, 'first: the lowest of the three is the first token\'s')
                else:
                    c(got[1] < p_first, 'middle: the lowest is below the first token\'s (not simply the first)', (got[1], p_first))
        c(results.get('first') and results.get('middle') and results['first'][1] != results['middle'][1],
          'the two models differ in the split character (control)', results)

    def case_char_probs_rule(self):
        """char-probs.h with its own test (patch 0047's tests/test-server-char-probs.cpp): split characters over 2 and
        3 tokens, a token over two characters, a cut character, lines and unknown bytes."""
        c = self.check
        if not self.a.char_probs_test:
            c(False, 'char_probs_rule: --char-probs-test is needed')
            return
        done = subprocess.run([self.a.char_probs_test], capture_output=True, text=True)
        c.same((done.returncode, done.stdout.strip()), (0, 'all passed'), "char-probs.h's own test")

    def case_utf8(self):
        """utf8.cpp against the program's decoding (Python's "replace") and json.hpp's replacement."""
        c = self.check
        if not self.a.utf8_test:
            c(False, 'utf8: --utf8-test is needed')
            return
        rnd = random.Random(568)
        samples = [b'', b'abc', '你好'.encode(), '你好'.encode()[:4], b'\xe4\xbd', b'\xed\xa0\x80', b'\xf4\x90\x80\x80',
                   b'\xc0\xaf', b'\xe0\x80\xaf', b'\xf0\x8f\xbf\xbf', b'\x80\x80', b'\xff', b'a\xe4b', '😀'.encode()[:3] + b'x']
        alphabet = [0x00, 0x41, 0x7f, 0x80, 0x8f, 0x90, 0x9f, 0xa0, 0xbf, 0xc0, 0xc1, 0xc2, 0xdf, 0xe0, 0xe1, 0xed, 0xee,
                    0xef, 0xf0, 0xf1, 0xf4, 0xf5, 0xff]
        samples += [bytes(rnd.choice(alphabet) for _ in range(rnd.randrange(1, 12))) for _ in range(3000)]
        samples += [os.urandom(rnd.randrange(1, 40)) for _ in range(1000)]
        text = ''.join((s.hex() or '-') + '\n' for s in samples)
        out = subprocess.run([self.a.utf8_test], input=text, capture_output=True, text=True, check=True).stdout.splitlines()
        c.same(len(out), len(samples), 'an answer for each input')
        python = json_hpp = spans = 0
        for s, line in zip(samples, out):
            ours, theirs, where = line.split(' ')
            ours = bytes.fromhex(ours) if ours != '-' else b''
            theirs = bytes.fromhex(theirs) if theirs != '-' else b''
            python += ours != s.decode('utf-8', 'replace').encode()
            json_hpp += ours != theirs
            points = [] if where == '-' else [tuple(map(int, x.split(':'))) for x in where.split(',')]
            spans += (len(points) != len(ours.decode()) or sum(n for _, n in points) != len(s)
                      or any(a + n != b for (a, n), (b, _) in zip(points, points[1:])))
        c.same(python, 0, "utf8.cpp against Python's replace")
        c.same(json_hpp, 0, "utf8.cpp against json.hpp's replace")
        c.same(spans, 0, 'the byte spans cover the input, one for each code point')
        # a prompt's last 64 KiB begin at the start of a character (patches 0037, 0039), never inside one
        cases, limit = [], 65536
        for tail in ('', 'é', '語', '😀', 'a語'):
            for extra in range(0, 5):
                text = ('x' * extra + '語' * 30000 + tail).encode()
                cases.append(text)
        lines = ''.join(f'cut {limit} {t.hex()}\n' for t in cases)
        out = subprocess.run([self.a.utf8_test], input=lines, capture_output=True, text=True, check=True).stdout.split()
        wrong = 0
        for text, got in zip(cases, out):
            got = b'' if got == '-' else bytes.fromhex(got)
            cut = len(text) - limit
            while cut > 0 and (text[cut] & 0xC0) == 0x80:
                cut += 1
            wrong += got != text[max(cut, 0):]
        c.same((len(out), wrong), (len(cases), 0), 'a prompt longer than 64 KiB keeps its end from a character\'s start')
        c(any((t[len(t) - limit] & 0xC0) == 0x80 for t in cases if len(t) > limit), 'some cuts fall inside a character (control)')

    def case_same_text(self):
        """A few requests as the program sends them: the engine's text and segments are whisper-server's (the full
        run is tools/streaming-d/wcpp_server.py's sameness tool, #465 step 2's report)."""
        c = self.check
        if not self.a.server:
            c(False, 'same_text: --server is needed')
            return
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from whispernib import whispercpp_backend as backend
        forms = {'text': ('text', 'text'), 'segments': ('verbose_json', 'segments')}
        sounds = {'short': self.short, 'long': np.resize(self.clip, 40 * SAMPLE_RATE)}
        server_fields = [('language', 'zh'), ('temperature', '0.00'), ('temperature_inc', '0.20'), ('beam_size', '5'),
                         ('best_of', '5'), ('no_timestamps', 'false'), ('suppress_nst', 'true'), ('max_context', '224'),
                         ('prompt', PROGRAM['prompt']), ('carry_initial_prompt', 'true'),
                         ('no_language_probabilities', 'true')]
        # with the voice detection the synthetic clip is speech only at a low threshold (as in wcpp_server_test)
        detection = {'off': [('vad', 'false')],
                     'on': [('vad', 'true'), ('vad_threshold', '0.1'), ('vad_min_speech_duration_ms', '0'),
                            ('vad_min_silence_duration_ms', '2000'), ('vad_speech_pad_ms', '400')]}
        # the long sound only without the detection: it is the slowest request of the suite under the sanitizers
        asked = [('short', 'off'), ('short', 'on'), ('long', 'off')]
        old = {}
        log = os.path.join(self.tmp, 'same-server.log')
        self.logs.append(log)
        with Server(self.a.server, self.a.model, log, vad=self.a.vad, extra=['-t', '2', '-ng']) as s:
            for name, vad in asked:
                for kind, (rf, _) in forms.items():
                    body, ctype = multipart([('response_format', rf), *server_fields, *detection[vad]],
                                            wav_bytes(sounds[name]))
                    status, raw = s.request('POST', '/inference', body=body, headers={'Content-Type': ctype})
                    old[name, vad, kind] = (backend.text_from_response(raw) if kind == 'text' else
                                            [list(x) for x in backend.segments_from_verbose_json(json.dumps(raw))])
        with self.engine('same') as e:
            for name, vad in asked:
                fields = {k: (v == 'true' if v in ('true', 'false') else float(v) if k == 'vad_threshold' else int(v))
                          for k, v in detection[vad]}
                for kind, (_, fmt) in forms.items():
                    r = e.transcribe(sounds[name], **fields, format=fmt)
                    new = (backend.text_from_response(r['text']) if kind == 'text' else
                           [[s['start'], s['end'], s['text']] for s in r['segments']])
                    what = f'{name}, detection {vad}, {kind}'
                    c.same(new, old[name, vad, kind], f'{what}: the engine and whisper-server')
                    c(any(x.strip() for x in ([new] if kind == 'text' else [s[2] for s in new])),
                      f'{what}: there is a text (control)')

    # -- the preview (#465 step 3): wcpp_server_test's cases api, bad_adapter, kv_growth, alloc_failures --------------

    def preview_clips(self):
        clip = self.clip[:28 * SAMPLE_RATE]
        return clip, np.tile(clip, 5)[:58 * SAMPLE_RATE]        # the long one keeps a feed running for many steps

    def plain_text(self):
        """What the recognition of 8 s of the clip answers on an engine without a preview: the answer a recognition
        beside the preview, or on an engine whose preview failed, must give too."""
        if not hasattr(self, '_plain'):
            with self.engine('preview-plain') as e:
                self._plain = e.transcribe(self.clip[:8 * SAMPLE_RATE], format='segments', prompt='')
        return self._plain

    def threads_of(self, e):
        return len(os.listdir(f'/proc/{e.proc.pid}/task'))

    def running(self, e, pcm):
        """A thread that feeds `pcm` to the current take, once it is surely running a step."""
        box, take = {}, e.take

        def go():
            try:
                box['reply'] = e.feed(pcm, take)
            except OSError as x:
                box['reply'] = type(x).__name__
            box['end'] = time.monotonic()
        t = threading.Thread(target=go)
        t.box = box
        t.start()
        time.sleep(0.3 * self.a.slow)
        self.check(t.is_alive(), 'the long feed is still running (else the case proves nothing)')
        return t

    def quick(self, e, header, what, limit=0.5):
        t0 = time.monotonic()
        r = e.ask(header)
        took = time.monotonic() - t0
        self.check(took < limit * self.a.slow, f'{what} answers at once while a feed runs', round(took, 3))
        return r

    def play(self, e, pcm, chunk=SAMPLE_RATE // 2, spoken=None):
        """The whole clip in chunks: [(committed, provisional)] after every feed that ran a step, and the last
        answer."""
        out, r = [], {}
        for at in range(0, len(pcm), chunk):
            r = e.feed(pcm[at:at + chunk])
            if not isinstance(r, dict) or r.get('status') != 'ok':
                return out, r
            if r['steps']:
                out.append((r['committed'], r['provisional']))
                if spoken is not None:
                    spoken.add(r['committed'] + r['provisional'])
        return out, r

    def case_api(self):
        """The preview's operations as whisper-server's /stream routes (wcpp_server_test's case api)."""
        c, slow = self.check, self.a.slow
        if not self.a.adapter:
            c(False, 'api: --adapter is needed')
            return
        clip, long = self.preview_clips()
        spoken = set()
        with self.engine('api', adapter=self.a.adapter) as e:
            c(e.up, 'the engine starts with the adapter')
            c.same(e.stream_lines(), START, 'the start-up lines, in order (whisper-server\'s)')
            log = e.log()
            c(log.find('whispernib-stream: ready') < log.find('whispernib-engine: ready'), '`ready` after the preview')
            c('block cache' in log, 'the log names the block cache (control of the check without an adapter)')
            info = e.op('info')
            stream = dict(info.get('stream', {}))
            c(isinstance(stream.pop('ftype', None), int), 'info names the preview\'s ftype')
            c.same(stream, {'status': 'ready', 'api': 3, 'adapter': True, 'language': 'zh', 'sample_rate': 16000,
                            'format': 's16le', 'max_feed_bytes': 2 * MAX_FEED}, 'info: the preview, as /stream/info')
            c.same(info.get('operations'), ['info', 'transcribe', 'begin', 'reset', 'feed', 'cancel'], 'info: the operations')
            rest = self.threads_of(e)
            self.rest_rss = self.rss_kb(e.proc.pid)

            # before the first begin
            c.same(e.feed(clip[:10]).get('code'), 'no_take', 'feed before begin')
            c.same(e.op('reset').get('code'), 'no_take', 'reset before begin')
            c.same(e.cancel(1), {'status': 'ok', 'cancelled': False}, 'cancel with no take')

            # a take
            r = e.op('begin')
            c.same(r, {'status': 'ok', 'take': e.take}, 'begin')
            c(isinstance(e.take, int) and e.take > 1, 'a take has a number', e.take)
            c.same(e.feed(clip[:0]), {'status': 'ok', 'take': e.take, 'committed': '', 'provisional': '', 'steps': []},
                   'an empty feed')
            steps, last = self.play(e, clip, spoken=spoken)
            n_want = sum(2 * k + 2.03 <= len(clip) / SAMPLE_RATE for k in range(1, 12))
            c(len(steps) >= n_want, 'every due step ran', (len(steps), n_want))
            c(all(b[0].startswith(x[0]) for x, b in zip(steps, steps[1:])), 'the committed text only grows')
            c(len(last.get('committed', '')) > 5, 'the take has committed text', len(last.get('committed', '')))
            self.preview_refused(e, clip, last)
            self.preview_guessed(e, last)

            # reset: a new take, no text; the same sound gives the same text
            before = e.take
            c.same(e.op('reset').get('status'), 'ok', 'reset')
            c(e.take > before, 'reset gives a later number')
            c.same(e.feed(clip[:0]).get('committed'), '', 'reset drops the text')
            r = e.feed(clip)
            c(len(r.get('steps', [])) >= n_want and all(x['event'] in ('block', 'cut') and x['block_ms'] > 0 and x['decoder_ms'] > 0
                                                       for x in r['steps']), 'one feed runs all its steps, with their times')
            c.same((r.get('committed'), r.get('provisional')), steps[-1], 'one feed gives the text of many small ones')

            self.preview_cancelling(e, clip, long, steps)
            self.preview_leaving(e, clip, long, steps)
            self.preview_concurrent(e, long, rest)
            self.preview_begins_at_once(e, clip)
            self.preview_places(e, clip)
            self.preview_sixty(e, clip)
            self.preview_events(long)
            self.preview_end_while_starting()
            self.preview_cancel_after_steps(clip)

            # the end with a feed running: SIGTERM ends the engine in order, the feed is told `stopping`
            e.op('begin')
            t = self.running(e, long)
            t0 = time.monotonic()
            c.same(e.stop(), EXIT['ok'], 'exit code after SIGTERM with a feed running')
            took = time.monotonic() - t0
            t.join(30 * slow)
            reply = t.box.get('reply')
            c(isinstance(reply, dict) and reply.get('code') == 'stopping', 'the running feed is told', reply)
            c(took < 5 * slow, 'the end does not wait for the feed', round(took, 2))
            c('a feed was given up: the engine is ending' in e.log(), 'the log says it')
            log = e.log()
            c(len(spoken) > 0 and not any(x in log for text in spoken if text for x in (text, text[:12])),
              'the log holds none of the text')

    def preview_refused(self, e, clip, last):
        """Requests that are refused leave the take as it was. whisper-server's HTTP-only refusals (half a sample,
        an odd number of bytes, a form, chunked, a web page) have no counterpart: the header counts samples, and there
        is no HTTP."""
        c, take = self.check, e.take
        for header, pcm, want, what in [
                ({'op': 'feed', 'take': take, 'samples': MAX_FEED + 1}, None, 'too_large', 'more than 60 s'),
                ({'op': 'feed', 'take': 'x', 'samples': 1}, [0], 'bad_request', 'take "x"'),
                ({'op': 'feed', 'take': str(take), 'samples': 1}, [0], 'bad_request', 'take as a string'),
                ({'op': 'feed', 'take': 0, 'samples': 1}, [0], 'bad_request', 'take 0'),
                ({'op': 'feed', 'take': -1, 'samples': 1}, [0], 'bad_request', 'take -1'),
                ({'op': 'feed', 'take': 2**63, 'samples': 1}, [0], 'bad_request', 'take 2^63'),
                ({'op': 'feed', 'take': 1.5, 'samples': 1}, [0], 'bad_request', 'take 1.5'),
                ({'op': 'feed', 'take': 99, 'samples': 1}, [0], 'stale_take', 'a take that is not the current one'),
                ({'op': 'feed', 'take': take}, None, 'bad_request', 'no samples'),
                ({'op': 'feed', 'take': take, 'samples': -1}, None, 'bad_request', 'samples -1'),
                ({'op': 'feed', 'take': take, 'samples': 1, 'language': 'en'}, [0], 'bad_request', 'a field of another op'),
                ({'op': 'cancel', 'take': take, 'samples': 0}, None, 'bad_request', 'cancel with samples'),
                ({'op': 'begin', 'take': take}, None, 'bad_request', 'begin with a take'),
                ({'op': 'reset', 'x': 1}, None, 'bad_request', 'reset with a field')]:
            got = answer_of(e.raw(frame(header, pcm)))
            c.same((got or {}).get('code'), want, f'feed: {what}' if header['op'] == 'feed' else what)
        self.refused(e, frame({'op': 'feed', 'take': take, 'samples': 10}, np.zeros(20)), '', 'feed: more sound than said')
        for op in ({'op': 'begin'}, {'op': 'reset'}, {'op': 'cancel', 'take': take + 1}):
            self.refused(e, frame(op) + b'\0\0', '', f'{op["op"]}: bytes after the header')
        r = answer_of(e.raw(frame({'op': 'feed', 'take': take, 'samples': 100}, np.zeros(50)), wait=30))
        c.same((r or {}).get('code'), 'timeout', 'feed: less sound than said')
        r = e.feed(clip[:0])
        c.same((r.get('status'), r.get('committed'), r.get('provisional'), r.get('take')),
               ('ok', last['committed'], last['provisional'], take), 'the refused feeds changed nothing')

    def preview_guessed(self, e, last):
        """A take belongs to whoever began it (patch 0046): a wrong number gets no text and no number, and changes
        nothing."""
        c, take = self.check, e.take
        far = 2**63 - 1
        for op, header, want in [('feed', {'op': 'feed', 'samples': 0}, 'bad_request'),
                                 ('cancel', {'op': 'cancel'}, 'bad_request'),
                                 ('feed', {'op': 'feed', 'take': 1, 'samples': 0}, 'stale_take'),
                                 ('cancel', {'op': 'cancel', 'take': 1}, None),
                                 ('feed', {'op': 'feed', 'take': far, 'samples': 0}, 'stale_take'),
                                 ('cancel', {'op': 'cancel', 'take': far}, None),
                                 ('feed', {'op': 'feed', 'take': take - 1, 'samples': 0}, 'stale_take'),
                                 ('cancel', {'op': 'cancel', 'take': take + 1}, None)]:
            r = e.ask(header)
            what = f'{op} {header.get("take", "without a number")}'
            if want:
                c.same(r.get('code'), want, what)
            else:
                c.same(r, {'status': 'ok', 'cancelled': False}, f'{what}: a late or wrong cancel ends nothing')
            c(not {'take', 'committed', 'provisional'} & r.keys(), f'{what}: no text, no number', r)
        r = e.feed(np.zeros(0, dtype=np.int16))
        c.same((r.get('status'), r.get('committed')), ('ok', last['committed']), 'the take goes on, with its text (control)')
        with self.engine('api-other', adapter=self.a.adapter) as other:
            takes = [other.op('begin')['take'] for _ in range(8)]
        c(all(a < b for a, b in zip(takes, takes[1:])), 'a later take has a higher number')
        low = [n % 2**40 for n in takes]
        c(len(set(low)) == 8 and max(low) > 2**33 and take not in takes and len({b - a for a, b in zip(low, low[1:])}) == 7,
          'the numbers cannot be told from the ones before, or from another start of the engine')

    def preview_cancelling(self, e, clip, long, steps):
        c = self.check
        e.op('begin')
        t0 = time.monotonic()
        c.same(e.feed(long).get('status'), 'ok', 'a long feed alone (the measure of the cancel below)')
        whole = time.monotonic() - t0
        take = e.op('begin')['take']
        t = self.running(e, long)
        c.same(self.quick(e, {'op': 'info'}, 'info').get('status'), 'ok', 'info during a feed')
        r = self.quick(e, {'op': 'cancel', 'take': take}, 'cancel')
        done = time.monotonic()
        c.same(r, {'status': 'ok', 'cancelled': True}, 'cancel during a feed')
        t.join(60 * self.a.slow)
        c.same((t.box.get('reply') or {}).get('code'), 'cancelled', 'the running feed says it was cancelled')
        self.cancel_ms = round(1000 * (t.box.get('end', done) - done))
        # the running feed stops at its next decoder pass, not after all its steps: far below what the feed needs
        # alone. Both times come from the same engine on the same runner, so a slow runner moves both
        # (asan on GitHub, run 53201806230: the feed alone 8.8 s, the cancel after 3 s, it ended 0.3 s later)
        c(whole > 1.5 * 0.3 * self.a.slow, 'the cancel came in the first part of the feed (control)',
          (round(1000 * whole), round(300 * self.a.slow)))
        c(self.cancel_ms < 1000 * whole / 3, 'the cancel ends the feed within a third of what it needs alone',
          (self.cancel_ms, round(1000 * whole)))
        c.same(e.feed(clip[:10]).get('code'), 'cancelled', 'feed after cancel')
        c.same(e.cancel(), {'status': 'ok', 'cancelled': True}, 'cancel twice')
        c.same(e.op('begin').get('status'), 'ok', 'begin after cancel')
        c.same(e.cancel(take).get('cancelled'), False, 'a late cancel of the take before')
        c.same(self.play(e, clip)[0], steps, 'the text after a cancelled take')
        e.cancel()
        c.same(e.op('reset').get('status'), 'ok', 'reset after cancel')
        c.same(e.feed(clip[:10]).get('status'), 'ok', 'feed after cancel and reset')
        # begin twice, then once more while the second take's feed runs
        a, b = e.op('begin')['take'], e.op('begin')['take']
        c(b > a, 'a double begin gives a new take')
        t = self.running(e, long)
        c.same(e.op('begin').get('status'), 'ok', 'begin during a feed')
        t.join(60 * self.a.slow)
        c.same((t.box.get('reply') or {}).get('code'), 'cancelled', 'begin ends the feed of the take before')
        c.same(e.feed(clip[:10], b).get('code'), 'stale_take', 'feed for the take before')
        c.same(self.play(e, clip)[0], steps, 'the text of the take after')

    def preview_leaving(self, e, clip, long, steps):
        """Callers that go away."""
        c = self.check
        e.op('begin')
        last = self.play(e, clip)[1]
        with e.connect() as k:                          # half of its sound
            k.sendall(frame({'op': 'feed', 'take': e.take, 'samples': 160000}, np.ones(50000, dtype=np.int16)))
        time.sleep(0.3 * self.a.slow)
        r = e.feed(clip[:0])
        c.same((r.get('committed'), r.get('provisional')), (last['committed'], last['provisional']),
               'half of the sound feeds nothing')
        self.preview_caller_leaves(clip, steps)

    def preview_caller_leaves(self, clip, steps):
        """A caller that leaves while its feed waits for the lock: the first decoder pass after it gets the lock sees
        that, and the take is over. The feed before it holds the lock in a build for the tests' pause after its steps,
        so the moment does not depend on the runner's speed (a fixed sleep during a long feed did: asan on GitHub, runs
        53170750417 and 53176425766)."""
        c, slow = self.check, self.a.slow
        if not self.testing_build():
            c.skip('a caller that leaves during its feed', 'not a build for the tests')
            return
        env = {'WHISPERNIB_ENGINE_TEST_AFTER_STEPS_MS': str(int(3000 * slow))}
        with self.engine('api-leave', adapter=self.a.adapter, env=env) as e:
            take = e.op('begin')['take']
            box = {}
            t = threading.Thread(target=lambda: box.update(r=e.feed(clip[:5 * SAMPLE_RATE], take)))
            t.start()
            end = time.monotonic() + 60 * slow
            while 'test: a pause after the steps' not in e.log() and time.monotonic() < end and t.is_alive():
                time.sleep(0.01)
            with e.connect() as k:
                k.sendall(frame({'op': 'feed', 'take': take, 'samples': 5 * SAMPLE_RATE}, clip[:5 * SAMPLE_RATE]))
                time.sleep(0.2 * slow)
                c(t.is_alive() and 'test: a pause after the steps' in e.log(),
                  'the first feed holds the lock when the caller of the second one leaves (control)')
            t0 = time.monotonic()
            t.join(120 * slow)
            c.same(box.get('r', {}).get('status'), 'ok', 'the first feed itself is answered')
            end = time.monotonic() + 60 * slow
            while 'the caller left: its feed was given up' not in e.log() and time.monotonic() < end:
                time.sleep(0.02)
            r = e.feed(clip[:0], take)
            c.same(r.get('code'), 'cancelled', 'a caller that leaves during its feed ends the take')
            self.leave_ms = round(1000 * (time.monotonic() - t0))
            c('the caller left: its feed was given up, the take is over' in e.log(), 'the log says it')
            c.same(e.op('begin').get('status'), 'ok', 'begin after a caller left')
            c.same(self.play(e, clip)[0], steps, 'the text after a caller left')

    def preview_concurrent(self, e, long, rest):
        """A recognition beside a feed: neither waits for the other (they have a compute queue each, patch 0032), and
        the recognition's text is the one of an engine without a preview."""
        c = self.check
        e.op('begin')
        t = self.running(e, long)
        busy = self.threads_of(e)
        t0 = time.monotonic()
        r = e.transcribe(self.clip[:8 * SAMPLE_RATE], format='segments', prompt='')
        took = time.monotonic() - t0
        c.same(r.get('status'), 'ok', 'a recognition during a feed')
        c(t.is_alive(), 'the recognition ended before the feed that ran when it came (they do not wait for each other)',
          round(took, 2))
        t.join(120 * self.a.slow)
        c.same((t.box.get('reply') or {}).get('status'), 'ok', 'the feed that ran beside the recognition')
        c.same(r, e.transcribe(self.clip[:8 * SAMPLE_RATE], format='segments', prompt=''),
               'the recognition gives the same answer beside a feed')
        c.same(r, self.plain_text(), 'the recognition gives the answer of an engine without a preview')
        time.sleep(0.2 * self.a.slow)
        after = self.threads_of(e)
        self.threads = {'at rest': rest, 'feed beside a recognition': busy, 'after': after,
                        'rss_kb_at_rest': self.rest_rss}
        print(f'threads: {self.threads}', flush=True)
        c(busy > rest, 'a feed computes on threads of its own (control)', self.threads)
        c.same(after, rest, 'the threads of a feed and of a recognition go when they end')

    def preview_places(self, e, clip):
        """Four recognitions hold four connections (one computes, three wait for it): a cancel is answered at once
        (engine.h CONNECTIONS; with 4 places it waited as the fifth caller, the second reader measured 16.7 s)."""
        c, slow = self.check, self.a.slow
        long = np.resize(self.clip, 60 * SAMPLE_RATE)
        take = e.op('begin')['take']
        held = []
        for _ in range(4):
            k = e.connect(600)
            k.sendall(frame({**PROGRAM, 'samples': len(long), 'beam_size': 5}, long))
            held.append(k)
        time.sleep(0.3 * slow)
        r = self.quick(e, {'op': 'cancel', 'take': take}, 'a cancel beside four recognitions')
        c.same(r, {'status': 'ok', 'cancelled': True}, 'a cancel beside four recognitions')
        for k in held:
            k.close()
        c.same(e.op('info').get('status'), 'ok', 'the engine goes on after the recognitions left')

    def preview_sixty(self, e, clip):
        """A feed of exactly 60 s is taken (whisper-server's max_feed_bytes is the largest body it keeps); the
        program may send that much after a stall (whisper_stream_wcpp.MAX_FEED)."""
        e.op('begin')
        try:
            r = e.feed(np.resize(clip, MAX_FEED))
        except OSError as x:            # a refusal before the sound is read breaks the send
            r = {'status': type(x).__name__}
        self.check.same((r.get('status'), len(r.get('steps', [])) > 0), ('ok', True), 'a feed of exactly 60 s')

    def preview_events(self, long):
        """The steps of a take of 58 s in 2 s feeds, with their cuts, against whisper-server's: event, piece, step,
        committed and provisional after every feed (the program's _schedule moves its piece on `cut`). The times are not
        compared; block_ms is block + look-ahead on both sides, read (preview.cpp, stream-routes.h)."""
        c = self.check
        if not self.a.server:
            c(False, 'preview events: --server is needed')
            return
        if self.tsan:
            c.skip('preview events against whisper-server', 'under tsan: it compares texts, and the asan job runs it')
            return

        def seen(r):
            return [[x['event'], x['piece'], x['step']] for x in r.get('steps', [])], r.get('committed'), r.get('provisional')
        log = os.path.join(self.tmp, 'events-server.log')
        self.logs.append(log)
        old = []
        with Server(self.a.server, self.a.model, log, adapter=self.a.adapter, extra=['-t', '2', '-ng']) as s:
            s.post('/stream/begin')
            for at in range(0, len(long), 2 * SAMPLE_RATE):
                status, r = s.post(f'/stream/feed?take={s.take}', long[at:at + 2 * SAMPLE_RATE].tobytes())
                old.append(seen(r) if status == 200 else ('error', status))
        new = []
        with self.engine('events', adapter=self.a.adapter) as e:
            e.op('begin')
            for at in range(0, len(long), 2 * SAMPLE_RATE):
                new.append(seen(e.feed(long[at:at + 2 * SAMPLE_RATE])))
        new = [tuple(x) for x in new]
        old = [tuple(x) if isinstance(x, list) else x for x in old]
        c(any(st[0] == 'cut' for x in old if x[0] != 'error' for st in x[0]), 'whisper-server cut a piece (control)')
        c.same(new, old, 'the steps, their events and texts after every feed, as whisper-server\'s')

    def preview_end_while_starting(self):
        """SIGTERM while the preview is being made ends the engine between its steps, not after all of them (the
        second reader: 22 s with r7.1). A build for the tests pauses before each step."""
        c, slow = self.check, self.a.slow
        if not self.testing_build():
            c.skip('the end while the preview starts', 'not a build for the tests')
            return
        env = {'WHISPERNIB_ENGINE_TEST_START_PAUSE_MS': str(int(2000 * slow))}
        e = self.engine('api-start-end', adapter=self.a.adapter, env=env, wait=False)
        end = time.monotonic() + 120 * slow
        while 'test: a pause before the step adapter' not in e.log() and time.monotonic() < end and e.proc.poll() is None:
            time.sleep(0.01)
        t0 = time.monotonic()
        e.proc.send_signal(signal.SIGTERM)
        try:
            code = e.proc.wait(60 * slow)
        except subprocess.TimeoutExpired:
            code = 'still there'
        took = time.monotonic() - t0
        e.stop()
        log = e.log()
        c('test: a pause before the step adapter' in log, 'the start paused before the adapter (control)')
        c.same(code, EXIT['ok'], 'SIGTERM while the preview starts: exit 0')
        c('allocating adapter' not in log and 'whispernib-engine: ready' not in log,
          'no step after the signal', [x for x in log.splitlines() if 'whispernib-stream' in x][-2:])
        c(took < 2 * 2.0 * slow, 'it ends at the next step, not after all of them', round(took, 2))

    def preview_begins_at_once(self, e, clip):
        """Begins on every connection at once, beside empty feeds: each take gets its own number, and the last one
        runs. This is also where ThreadSanitizer is to see a begin that takes no lock (native-sanitizers.sh's control):
        with only the begin during one long feed, that control made the suite red but got no report on GitHub."""
        c = self.check
        takes, errors = [], []

        def begins():
            # begins only, back to back: a feed between them takes the lock and puts them in a row again (with one
            # after each begin, tsan reported the control in 2 of 3 runs on GitHub, 53206186584 not)
            for _ in range(40):
                r = e.op('begin')
                (takes if r.get('status') == 'ok' else errors).append(r.get('take', r))
        threads = [threading.Thread(target=begins) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120 * self.a.slow)
        c.same(errors, [], 'begins at once: every one is answered ok')
        c.same(len(set(takes)), len(takes), 'begins at once: each take has its own number')
        last = e.op('begin')['take']
        c(last > max(takes, default=0), 'a later begin has a higher number', (last, max(takes, default=0)))
        r = e.feed(clip[:5 * SAMPLE_RATE])
        c.same((r.get('status'), len(r.get('steps', []))), ('ok', 1), 'after them a take runs its steps')

    def preview_cancel_after_steps(self, clip):
        """A cancel that comes after the last decoder pass of a feed, before its answer: the text is not wanted any more
        and the feed answers cancelled (whisper-server's check after the steps). Only a build for the tests can hold
        the feed in that moment."""
        c, slow = self.check, self.a.slow
        if not self.testing_build():
            c.skip('a cancel after the last step', 'not a build for the tests')
            return
        env = {'WHISPERNIB_ENGINE_TEST_AFTER_STEPS_MS': str(int(2000 * slow))}
        with self.engine('api-after-steps', adapter=self.a.adapter, env=env) as e:
            take = e.op('begin')['take']
            box = {}
            t = threading.Thread(target=lambda: box.update(r=e.feed(clip[:5 * SAMPLE_RATE], take)))
            t.start()
            end = time.monotonic() + 60 * slow
            while 'test: a pause after the steps' not in e.log() and time.monotonic() < end and t.is_alive():
                time.sleep(0.01)
            c('test: a pause after the steps' in e.log(), 'the feed ran its step and waits (control)')
            c.same(e.cancel(take), {'status': 'ok', 'cancelled': True}, 'a cancel after the last step')
            t.join(30 * slow)
            c.same(box.get('r', {}).get('code'), 'cancelled', 'the feed answers cancelled, without its text')
            c.same(e.feed(clip[:10], take).get('code'), 'cancelled', 'and the take is over')

    def case_bad_adapter(self):
        """An adapter that cannot be loaded: the engine starts and transcribes, the preview says why and every preview
        operation answers no_stream (wcpp_server_test's case bad_adapter)."""
        c = self.check
        if not (self.a.adapter and self.a.wrong_adapter):
            c(False, 'bad_adapter: --adapter and --wrong-adapter are needed')
            return
        want = self.plain_text()
        for name, path, message in [('wrong', self.a.wrong_adapter, 'made for another base model'),
                                    ('missing', os.path.join(self.tmp, 'no-such.gguf'), None)]:
            with self.engine('adapter-' + name, adapter=path) as e:
                c(e.up, f'{name} adapter: the engine starts')
                lines = e.stream_lines()
                c.same(lines[:-1], START[:5], f'{name} adapter: the start-up lines')
                c(bool(lines) and lines[-1].startswith(f'failed {ERR_ADAPTER} adapter: '), f'{name} adapter: the failure line', lines[-1:])
                if message:
                    c(message in e.log(), f"{name} adapter: the library's own message")
                s = e.op('info').get('stream', {})
                c.same((s.get('status'), s.get('code'), s.get('step')), ('failed', ERR_ADAPTER, 'adapter'), f'{name} adapter: info')
                for header in ({'op': 'begin'}, {'op': 'reset'}, {'op': 'cancel', 'take': 5},
                               {'op': 'feed', 'take': 5, 'samples': 1}):
                    r = answer_of(e.raw(frame(header, [0] if header['op'] == 'feed' else None)))
                    c.same(((r or {}).get('code'), (r or {}).get('stream', {}).get('status')), ('no_stream', 'failed'),
                           f'{name} adapter: {header["op"]}')
                c.same(e.transcribe(self.clip[:8 * SAMPLE_RATE], format='segments', prompt=''), want,
                       f'{name} adapter: a recognition')
        with self.engine('language', adapter=self.a.adapter, extra=['--stream-language', 'xx']) as e:
            c.same(e.stream_lines()[-1:], ['failed -1 stream: invalid argument'], 'an unknown --stream-language')
        with self.engine('off') as e:
            s = e.op('info').get('stream', {})
            c.same(s.get('status'), 'off', 'without --stream-adapter: info says off')
            c.same(e.op('begin').get('code'), 'no_stream', 'without --stream-adapter: begin')
            c('block cache' not in e.log() and not e.stream_lines(), 'without --stream-adapter nothing of it is made')
        # command-line texts that the library would log in a line of 1,024 bytes or more
        for extra, what in ((['--stream-language', 'x' * 33], 'a --stream-language of 33 bytes'),
                            (['--stream-adapter', '/' + 'a' * 900], 'an adapter path of 901 bytes')):
            e = self.engine('long-option', extra=extra, wait=False)
            try:
                code = e.proc.wait(60 * self.a.slow)
            except subprocess.TimeoutExpired:
                code = 'still running'
            e.stop()
            c.same(code, EXIT['usage'], what)

    def library(self, name, source):
        """The path of the LD_PRELOAD library made from `source` (wcpp_server_test's)."""
        src, lib = (os.path.join(self.tmp, name + end) for end in ('.c', '.so'))
        if not os.path.exists(lib):
            with open(src, 'w') as f:
                f.write(source)
            subprocess.run(['cc', '-shared', '-fPIC', '-O1', '-o', lib, src, '-ldl'], check=True)
        return lib

    def failing(self, name, adapter, at, times=0, at_least=None, wait=True):
        """An engine whose allocations of `at_least` bytes or more fail from number `at` on (`times` of them, 0: all),
        and a function that says how many it has made."""
        lib, count = self.library('fail', SHIM), os.path.join(self.tmp, name + '.count')
        open(count, 'w').close()

        def made():
            with open(count) as f:
                return len(f.readlines())
        env = {'LD_PRELOAD': lib, 'FAIL_AT': str(at), 'FAIL_FOR': str(times), 'FAIL_LOG': count,
               'FAIL_MIN': str(at_least or self.a.alloc_min)}
        return self.engine(name, adapter=adapter, env=env, wait=wait), made

    def case_kv_growth(self):
        """Patch 0014 through the engine: whisper_full cannot enlarge its KV cache for the beam; the answer is
        `failed`, and the state stays usable (wcpp_server_test's case kv_growth)."""
        c = self.check
        if not self.a.alloc_failures:
            c.skip('kv_growth', 'needs --alloc-failures (asan only: tsan\'s runtime needs the allocations)')
            return
        sound = self.clip[:8 * SAMPLE_RATE]
        fields = dict(format='segments', prompt='')
        e, made = self.failing('kv-count', None, 0, at_least=self.a.kv_min)
        before = made()
        want = e.transcribe(sound, **fields)
        c.same(made() - before, 1, 'the first request with a beam makes one large allocation (control)')
        c(len(want.get('segments', [])) > 0, 'the clip has speech (control)', want)
        e.stop()
        e, made = self.failing('kv-fail', None, before + 1, times=2, at_least=self.a.kv_min)
        for more, what in (({}, 'the KV cache cannot grow'), ({'language': 'auto'}, 'the same again, after language detection')):
            r = e.transcribe(sound, **fields, **more)
            c.same((r.get('status'), r.get('code')), ('error', 'failed'), f'a recognition: {what}')
        c.same(made() - before, 2, 'both requests tried the allocation')
        c.same(e.transcribe(sound, **fields), want, 'a recognition when there is memory again')
        c(e.log().count('whisper_kv_cache_init() failed for self-attention cache') == 2, "whisper_full's own message, twice")
        c.same(e.stop(), EXIT['ok'], 'exit code after SIGTERM (the state is freed once)')

    def case_alloc_failures(self):
        """Memory that runs out at each large allocation of the start in turn (wcpp_server_test's case
        alloc_failures): the model or the first recognition end the engine with exit 3 or 4, a later step leaves it
        running without a preview, and the failure line names its step."""
        c = self.check
        if not self.a.alloc_failures:
            c.skip('alloc_failures', 'needs --alloc-failures (asan only)')
            return
        if not self.a.adapter:
            c(False, 'alloc_failures: --adapter is needed')
            return
        want = self.plain_text()
        e, made = self.failing('fail-0', self.a.adapter, 0)
        total = made()
        c(e.up and e.stream_lines() == START, 'the counting library changes nothing (control)', e.stream_lines()[-2:])
        e.stop()
        c(total > 5, 'the start-up makes large allocations (control)', total)
        seen = {}
        for n in range(1, total + 1):
            e, _ = self.failing(f'fail-{n}', self.a.adapter, n, wait=False)
            end = time.monotonic() + 120 * self.a.slow
            while time.monotonic() < end and e.proc.poll() is None and 'whispernib-engine: ready' not in e.log():
                time.sleep(0.02)
            up = 'whispernib-engine: ready' in e.log()
            lines, code = e.stream_lines(), e.proc.poll()
            if lines == START[:1] and code is not None and code < 0:
                # whisper.cpp itself aborts in whisper_model_load when the weights do not fit
                seen['model (aborted)'] = seen.get('model (aborted)', 0) + 1
                e.stop()
                continue
            c(code is None or code >= 0, f'allocation {n} fails: no signal', (code, lines[-1:]))
            m = re.match(r'failed (-?\d+) (\w+): ', lines[-1]) if lines else None
            c(bool(m) and len(lines) >= 2 and lines[-2] == f'allocating {m.group(2)}',
              f'allocation {n} fails: the failure line names its step', lines[-2:])
            if not m:
                e.stop()
                continue
            step = m.group(2)
            seen[step] = seen.get(step, 0) + 1
            if step in ('model', 'inference'):
                c.same((up, code), (False, EXIT[step]), f'allocation {n} ({step}): exit code')
            else:
                c(up, f'allocation {n} ({step}): the engine runs')
                c.same(int(m.group(1)), ERR_MEMORY, f'allocation {n} ({step}): code')
                c.same(e.op('info').get('stream', {}).get('status'), 'failed', f'allocation {n} ({step}): info')
                c.same(e.op('begin').get('code'), 'no_stream', f'allocation {n} ({step}): begin')
                c.same(e.transcribe(self.clip[:8 * SAMPLE_RATE], format='segments', prompt=''), want,
                       f'allocation {n} ({step}): a recognition')
                c.same(e.stop(), EXIT['ok'], f'allocation {n} ({step}): exit code')
            e.stop()
        self.alloc = {'allocations': total, 'failed_at': seen}
        print(f'alloc_failures: {self.alloc}', flush=True)
        c({'model', 'inference', 'adapter', 'stream', 'buffers'} <= seen.keys(), 'a failure in every allocating step was seen', seen)

    def sanitizers(self):
        reports = 0
        for path in self.logs:
            if os.path.exists(path):
                with open(path, encoding='utf-8', errors='replace') as f:
                    reports += len(re.findall(r'==ERROR: |WARNING: ThreadSanitizer|runtime error: ', f.read()))
        self.check.same(reports, 0, 'no sanitizer reports in the logs')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ('--engine', '--model', '--vad', '--clip'):
        p.add_argument(k, required=True)
    p.add_argument('--server')
    p.add_argument('--utf8-test')
    p.add_argument('--char-probs-test')
    p.add_argument('--only', nargs='+', choices=CASES)
    p.add_argument('--slow', type=float, default=1.0)
    p.add_argument('--logs')
    p.add_argument('--sanitizer', choices=('asan', 'tsan'))
    p.add_argument('--adapter', help="tiny_model.py's adapter.gguf: the preview's cases")
    p.add_argument('--wrong-adapter', help="tiny_model.py's wrong.gguf (case bad_adapter)")
    p.add_argument('--alloc-failures', action='store_true',
                   help='also the cases kv_growth and alloc_failures (an LD_PRELOAD library, needs cc; not with tsan)')
    p.add_argument('--kv-min', type=int, default=3000000, metavar='BYTES', help='as wcpp_server_test, for the tiny model')
    p.add_argument('--alloc-min', type=int, default=200000, metavar='BYTES')
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if a.logs:
            os.makedirs(a.logs, exist_ok=True)
            tmp = a.logs
        s = Suite(a, tmp)
        for case in a.only or CASES:
            if s.tsan and case in TSAN_SKIP:
                s.check.skip(case, 'under tsan: it compares texts, and the asan job runs it')
                continue
            n, t0 = s.check.n, time.monotonic()
            getattr(s, 'case_' + case)()
            print(f'{case}: {s.check.n - n} checks, {time.monotonic() - t0:.0f} s', flush=True)
        s.sanitizers()
        print(json.dumps({'engine_test': 'FAIL' if s.check.failed else 'PASS', 'checks': s.check.n, 'failed': s.check.failed,
                          # the second: from the caller's leaving until the take is seen over, with the first feed's
                          # test pause of 3 s x slow in it
                          'feed_ended_after_cancel_ms': s.cancel_ms, 'take_over_after_leave_ms': s.leave_ms,
                          'threads': s.threads, **s.alloc}))
        return 1 if s.check.failed else 0


if __name__ == '__main__':
    sys.exit(main())
