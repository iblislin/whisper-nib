#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Measure a transcription server: latency, real-time factor, throughput under concurrency and,
with reference texts, character error rate (#18, server plan Task 8; the numbers feed the
backend decision in docs/server-spike-report.md).

The tool posts every clip in a folder to `POST /v1/audio/transcriptions` (docs/api/openapi.yaml)
and records, per concurrency level:

- per-clip latency (request sent -> whole response received, one new connection per request),
  audio seconds and RTF (latency / audio seconds);
- p50 / p95 latency for clips bucketed <=5 s, 5-15 s and >15 s;
- throughput (audio seconds decoded per wall second) and the number of 503 answers; any other
  failure is counted as an error;
- with `--refs`, CER per clip and over the whole set (edits / reference characters, both texts
  normalised the way the eval set scores them: src/whisperwriter/evalset/metrics.py);
- with `--gpu-mem-cmd`, the peak of the numbers that command printed, sampled every second.

PRIVACY: the clips and reference texts are private recordings. The report, stdout and stderr hold
numbers and clip FILE NAMES only. The recognised text is compared and dropped; reference text,
response bodies (also error bodies) and the key are never written or printed. The URL is not
written to the report either: name the run with `--label`.

Real run against a GPU host (a measurement for the maintainer; no GPU is used by the tests):

    ~/venv/whisper-nib-314/bin/python tools/server_bench.py \\
        --url http://<gpu-host>:<port>/v1/audio/transcriptions --key-file <path-to-key-file> \\
        --clips <eval-clips-dir> --refs <refs.tsv> --concurrency 1,2,4 --warmup 3 --repeat 3 \\
        --gpu-mem-cmd 'nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i 1' \\
        --label cuda-candidate --out report.json

`--url` is the full transcription endpoint. `--clips` holds `*.wav` files. `--refs` is a UTF-8
TSV, one `<clip file name or stem><TAB><reference text>` per line. `--gpu-mem-cmd` is split with
shlex and run WITHOUT a shell; its output is read for numbers and the largest is the peak.
Exit code: 0 = ran and at least one request succeeded, 1 = no request succeeded, 2 = misconfigured.

Standard library only (plus the stdlib-only eval metrics).
"""
import argparse
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.evalset import metrics   # noqa: E402  (pure stdlib, no side effects)

BUCKETS = ('<=5s', '5-15s', '>15s')
_NUMBER = re.compile(r'\d+(?:\.\d+)?')


class Misconfigured(Exception):
    """A bad option or input: exit 2. The message never holds a secret or a text."""


# ---- pure helpers ---------------------------------------------------------------------------

def bucket_of(audio_s):
    if audio_s <= 5.0:
        return BUCKETS[0]
    if audio_s <= 15.0:
        return BUCKETS[1]
    return BUCKETS[2]


def percentile(values, pct):
    """Linear-interpolated percentile (the numpy default); None for an empty list."""
    if not values:
        return None
    data = sorted(values)
    pos = (len(data) - 1) * pct / 100.0
    low = int(pos)
    high = min(low + 1, len(data) - 1)
    return data[low] + (data[high] - data[low]) * (pos - low)


def mean(values):
    return sum(values) / len(values) if values else None


def cer_fraction(ref, hyp):
    """Edits over normalised reference characters; None when the reference has none."""
    edits, ref_len = metrics.cer(ref, hyp)
    return edits / ref_len if ref_len else None


def _number(value):
    return int(value) if float(value).is_integer() else float(value)


# ---- inputs ---------------------------------------------------------------------------------

def read_key(path):
    try:
        with open(path, encoding='utf-8') as f:
            key = f.read().strip()
    except OSError:
        raise Misconfigured('cannot read the key file')
    if not key:
        raise Misconfigured('the key file is empty')
    return key


def load_clips(folder):
    """[(file name, path, audio seconds)] of the *.wav files, sorted by name."""
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith('.wav'))
    except OSError:
        raise Misconfigured('cannot read the clips folder')
    clips = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            with wave.open(path, 'rb') as w:
                seconds = w.getnframes() / w.getframerate()
        except (wave.Error, EOFError, OSError, ZeroDivisionError):
            raise Misconfigured('unreadable WAV file: %s' % name)
        if seconds <= 0:
            raise Misconfigured('empty WAV file: %s' % name)
        clips.append((name, path, seconds))
    if not clips:
        raise Misconfigured('no *.wav files in the clips folder')
    return clips


def load_refs(path, clip_names):
    """{clip file name: reference text} for the clips that have one."""
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        raise Misconfigured('cannot read the refs file')
    by_key = {}
    for line in lines:
        if '\t' not in line:
            continue
        key, text = line.split('\t', 1)
        by_key[key.strip()] = text
    refs = {}
    for name in clip_names:
        stem = os.path.splitext(name)[0]
        if name in by_key:
            refs[name] = by_key[name]
        elif stem in by_key:
            refs[name] = by_key[stem]
    return refs


def parse_concurrency(text):
    try:
        levels = [int(p) for p in text.split(',')]
    except ValueError:
        raise Misconfigured('--concurrency must be comma-separated integers')
    if not levels or any(n < 1 for n in levels):
        raise Misconfigured('--concurrency values must be >= 1')
    return levels


# ---- one request ----------------------------------------------------------------------------

def multipart(fields, file_name, audio):
    boundary = 'wnbench' + secrets.token_hex(12)
    parts = []
    for name, value in fields.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                      % (boundary, name, value)).encode('utf-8'))
    safe_name = file_name.replace('"', '_').replace('\r', '_').replace('\n', '_')
    parts.append(('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
                  'Content-Type: audio/wav\r\n\r\n' % (boundary, safe_name)).encode('utf-8'))
    parts.append(audio)
    parts.append(('\r\n--%s--\r\n' % boundary).encode('utf-8'))
    return 'multipart/form-data; boundary=' + boundary, b''.join(parts)


def send(url, key, fields, name, audio, timeout):
    """Returns (kind, latency seconds, recognised text or None); kind is 'ok', '503' or 'error'.
    No body other than a 200's `text` is ever read into a value, and none is returned as text
    outside the comparison."""
    content_type, body = multipart(fields, name, audio)
    request = urllib.request.Request(url, data=body, method='POST', headers={
        'Content-Type': content_type, 'Authorization': 'Bearer ' + key, 'Accept': 'application/json'})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            latency = time.perf_counter() - start
            status = response.status
    except urllib.error.HTTPError as err:
        latency = time.perf_counter() - start
        try:
            err.read()
        except OSError:
            pass
        return ('503' if err.code == 503 else 'error'), latency, None
    except (urllib.error.URLError, OSError):
        return 'error', time.perf_counter() - start, None
    if status != 200:
        return 'error', latency, None
    try:
        text = json.loads(raw)['text']
    except (ValueError, KeyError, TypeError):
        return 'error', latency, None
    if not isinstance(text, str):
        return 'error', latency, None
    return 'ok', latency, text


# ---- VRAM sampler ---------------------------------------------------------------------------

class PeakSampler:
    """Runs `argv` (no shell) every second while active and keeps the largest number it printed."""

    def __init__(self, argv):
        self.argv = argv
        self.peak = None
        self._stop = threading.Event()
        self._thread = None

    def _sample(self):
        try:
            done = subprocess.run(self.argv, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return
        for token in _NUMBER.findall(done.stdout):
            value = float(token)
            if self.peak is None or value > self.peak:
                self.peak = value

    def _run(self):
        while True:
            self._sample()
            if self._stop.wait(1.0):
                return

    def __enter__(self):
        if self.argv:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc):
        if self._thread:
            self._stop.set()
            self._thread.join()
            self._sample()          # one last reading, for a level shorter than a second

    @property
    def result(self):
        return None if self.peak is None else _number(self.peak)


# ---- a concurrency level --------------------------------------------------------------------

def run_level(url, key, fields, clips, refs, concurrency, repeat, timeout, gpu_argv):
    jobs = [(name, path, seconds) for name, path, seconds in clips for _ in range(repeat)]
    audio_cache = {}
    for name, path, _ in clips:
        with open(path, 'rb') as f:
            audio_cache[name] = f.read()
    seconds_of = {name: seconds for name, _, seconds in clips}

    def one(job):
        name = job[0]
        kind, latency, text = send(url, key, fields, name, audio_cache[name], timeout)
        edits = ref_len = None
        if kind == 'ok' and name in refs:
            edits, ref_len = metrics.cer(refs[name], text)      # the text is dropped here
        return name, kind, latency, edits, ref_len

    with PeakSampler(gpu_argv) as sampler:
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results = list(pool.map(one, jobs))
        wall = time.perf_counter() - started

    ok = [r for r in results if r[1] == 'ok']
    per_clip = {}
    for name, _, seconds in clips:
        mine = [r for r in ok if r[0] == name]
        entry = {'audio_s': round(seconds, 3), 'ok': len(mine),
                 'latency_s': [round(r[2], 4) for r in mine]}
        entry['rtf_mean'] = round(mean([r[2] / seconds for r in mine]), 4) if mine else None
        scored = [(r[3], r[4]) for r in mine if r[4]]
        if scored:
            entry['cer'] = round(mean([e / n for e, n in scored]), 4)
            # counts, so that two reports can be compared clip by clip (tools/server-spike/gpu)
            entry['edits'] = [e for e, _ in scored]
            entry['ref_chars'] = scored[0][1]
        per_clip[name] = entry

    latencies = [r[2] for r in ok]
    rtfs = [r[2] / seconds_of[r[0]] for r in ok]
    buckets = {}
    for label in BUCKETS:
        lats = [r[2] for r in ok if bucket_of(seconds_of[r[0]]) == label]
        buckets[label] = {'count': len(lats),
                          'p50_s': _round(percentile(lats, 50)), 'p95_s': _round(percentile(lats, 95))}
    level = {
        'concurrency': concurrency,
        'requests': len(results),
        'ok': len(ok),
        'http_503': sum(1 for r in results if r[1] == '503'),
        'errors': sum(1 for r in results if r[1] == 'error'),
        'wall_s': round(wall, 3),
        'throughput_audio_s_per_s': round(sum(seconds_of[r[0]] for r in ok) / wall, 3) if wall else None,
        'latency_s': {'mean': _round(mean(latencies)), 'p50': _round(percentile(latencies, 50)),
                      'p95': _round(percentile(latencies, 95))},
        'rtf': {'mean': _round(mean(rtfs)), 'p50': _round(percentile(rtfs, 50)),
                'p95': _round(percentile(rtfs, 95))},
        'buckets': buckets,
        'per_clip': per_clip,
    }
    scored_all = [(r[3], r[4]) for r in ok if r[4]]
    if scored_all:
        level['cer_corpus'] = round(sum(e for e, _ in scored_all) / sum(n for _, n in scored_all), 4)
    if gpu_argv:
        level['peak_vram'] = sampler.result
    return level


def _round(value):
    return None if value is None else round(value, 4)


# ---- main -----------------------------------------------------------------------------------

def summary_line(level):
    parts = ['c=%d' % level['concurrency'], 'ok=%d/%d' % (level['ok'], level['requests']),
             '503=%d' % level['http_503'], 'err=%d' % level['errors']]
    if level['rtf']['mean'] is not None:
        parts.append('rtf=%.3f' % level['rtf']['mean'])
        parts.append('p50=%.3fs p95=%.3fs' % (level['latency_s']['p50'], level['latency_s']['p95']))
    if level['throughput_audio_s_per_s'] is not None:
        parts.append('throughput=%.2f audio-s/s' % level['throughput_audio_s_per_s'])
    if 'cer_corpus' in level:
        parts.append('cer=%.4f' % level['cer_corpus'])
    if level.get('peak_vram') is not None:
        parts.append('peak_vram=%s' % level['peak_vram'])
    return ' '.join(parts)


def build_parser():
    p = argparse.ArgumentParser(description='Benchmark a WhisperNib-compatible transcription server '
                                            '(numbers only: no transcript or reference text is stored).')
    p.add_argument('--url', required=True, help='full POST /v1/audio/transcriptions URL')
    p.add_argument('--key-file', required=True, help='file holding the API key (never printed)')
    p.add_argument('--clips', required=True, help='folder of *.wav clips')
    p.add_argument('--refs', help='TSV: <clip file name or stem><TAB><reference text>; enables CER')
    p.add_argument('--concurrency', default='1', help='comma-separated levels, e.g. 1,2,4')
    p.add_argument('--warmup', type=int, default=3, help='uncounted requests before the first level')
    p.add_argument('--repeat', type=int, default=3, help='times each clip is sent per level')
    p.add_argument('--out', required=True, help='report JSON path')
    p.add_argument('--model', default='whisper-1', help='the `model` form field')
    p.add_argument('--language', help='the optional `language` form field')
    p.add_argument('--field', action='append', default=[], metavar='NAME=VALUE',
                   help='another form field, e.g. vad_filter=true; the report names it, without the value')
    p.add_argument('--timeout', type=float, default=300.0, help='per-request timeout in seconds')
    p.add_argument('--gpu-mem-cmd', help='command (no shell) whose numeric output is the VRAM in use')
    p.add_argument('--label', default='', help='free-text name of this run, copied into the report')
    return p


def run(args):
    key = read_key(args.key_file)
    clips = load_clips(args.clips)
    refs = load_refs(args.refs, [c[0] for c in clips]) if args.refs else {}
    levels_wanted = parse_concurrency(args.concurrency)
    if args.warmup < 0 or args.repeat < 1:
        raise Misconfigured('--warmup must be >= 0 and --repeat >= 1')
    gpu_argv = None
    if args.gpu_mem_cmd:
        try:
            gpu_argv = shlex.split(args.gpu_mem_cmd)
        except ValueError:
            raise Misconfigured('cannot parse --gpu-mem-cmd')
        if not gpu_argv:
            raise Misconfigured('--gpu-mem-cmd is empty')
    fields = {'model': args.model, 'response_format': 'json'}
    if args.language:
        fields['language'] = args.language
    extra = [f.partition('=') for f in args.field]
    if any(not name or not equals for name, equals, _ in extra):
        raise Misconfigured('--field must be NAME=VALUE')
    fields.update((name, value) for name, _, value in extra)

    for i in range(args.warmup):
        name, path, _ = clips[i % len(clips)]
        with open(path, 'rb') as f:
            send(args.url, key, fields, name, f.read(), args.timeout)

    levels = []
    for concurrency in levels_wanted:
        level = run_level(args.url, key, fields, clips, refs, concurrency, args.repeat,
                          args.timeout, gpu_argv)
        levels.append(level)
        print(summary_line(level), flush=True)

    report = {
        'tool': 'server_bench', 'format': 1, 'label': args.label,
        'params': {'concurrency': levels_wanted, 'warmup': args.warmup, 'repeat': args.repeat,
                   'extra_fields': [name for name, _, _ in extra],
                   'clips': len(clips), 'clips_with_refs': len(refs),
                   'total_audio_s': round(sum(c[2] for c in clips), 3)},
        'levels': levels,
    }
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, ensure_ascii=True)
        f.write('\n')
    return 0 if any(level['ok'] for level in levels) else 1


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        return run(args)
    except Misconfigured as err:
        print('misconfigured: %s' % err, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
